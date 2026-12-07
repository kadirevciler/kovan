"""Hafıza geçidi: kurumun kendi sunucusunda, mem0 açık kaynak + yerel gömme modeli.

Kimse dışarıdaki bir mem0 hesabına bağlanmaz; gömme ve arama bu sunucuda yapılır, LLM anahtarı
gerekmez (damıtmayı istemci tarafında kişinin kendi aracı yapar, kayıtlar `infer=False` yazılır).

Geçidin denetledikleri (istemciden bağımsız, ikinci savunma hattı):
- `Authorization: Token` parmak izi kurum dosyasındaki listede olmalı.
- `X-Kovan-Kullanici` üye listesinde olmalı.
- Yazmada kapsam (birim:sorumluluk) o üyenin kendi sorumluluklarından biri olmalı.
- Okumada kapsam: kişi kendi kayıtları, kendi sorumlulukları ya da kendi birimi.
- Metin geçitte yeniden maskelenir; denetim günlüğüne içerik yazılmaz.

Çalıştırma (TLS'i önündeki ters vekil sağlar):
    python3 kovan.py sunucu --ayar /etc/kovan/sunucu.json
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import Kurum, kurum_cozumle
from .maske import maskele

AZAMI_GOVDE = 64 * 1024
AZAMI_METIN = 20000
TIPLER = ("tur", "damitik")


# --- Depolar -----------------------------------------------------------------------

class Depo:
    """mem0 eşlemesi: user_id=kişi, agent_id=kapsam (birim:sorumluluk), run_id=birim."""

    def ekle(self, metin: str, user_id: str, kapsam: str, birim: str, metadata: dict) -> str: ...
    def ara(self, sorgu: str, filtre: dict, limit: int) -> list[dict]: ...


class Mem0OSSDepo(Depo):
    """Üretim deposu: `pip install mem0ai` + yapılandırmadaki gömme modeli ve vektör deposu."""

    def __init__(self, mem0_ayar: dict):
        from mem0 import Memory  # yalnız sunucuda gerekir

        self.m = Memory.from_config(mem0_ayar)

    def ekle(self, metin, user_id, kapsam, birim, metadata):
        r = self.m.add([{"role": "user", "content": metin}], user_id=user_id, agent_id=kapsam,
                       run_id=birim, metadata=metadata, infer=False)
        sonuc = (r or {}).get("results") or [{}]
        return str(sonuc[0].get("id", ""))

    def ara(self, sorgu, filtre, limit):
        r = self.m.search(sorgu, limit=limit, **filtre)
        satirlar = r.get("results", []) if isinstance(r, dict) else r
        return [{"id": x.get("id"), "metin": x.get("memory"), "skor": x.get("score"),
                 "user_id": x.get("user_id"), "kapsam": x.get("agent_id"), "metadata": x.get("metadata") or {}}
                for x in satirlar]


def _vektor(metin: str) -> dict[str, float]:
    kelimeler = re.findall(r"\w+", metin.lower())
    v: dict[str, float] = {}
    for k in kelimeler:
        for i in range(max(1, len(k) - 2)):
            g = k[i : i + 3]
            v[g] = v.get(g, 0) + 1
    n = math.sqrt(sum(x * x for x in v.values())) or 1
    return {k: x / n for k, x in v.items()}


class BellekDepo(Depo):
    """Test ve deneme deposu: bellekte, harf üçlüsü benzerliğiyle arar. Üretimde kullanılmaz."""

    def __init__(self):
        self.kayitlar: list[dict] = []
        self.kilit = threading.Lock()

    def ekle(self, metin, user_id, kapsam, birim, metadata):
        with self.kilit:
            kid = str(uuid.uuid4())
            self.kayitlar.append({"id": kid, "metin": metin, "user_id": user_id, "kapsam": kapsam,
                                  "birim": birim, "metadata": metadata, "v": _vektor(metin)})
            return kid

    def ara(self, sorgu, filtre, limit):
        q = _vektor(sorgu)
        alan = {"user_id": "user_id", "agent_id": "kapsam", "run_id": "birim"}
        with self.kilit:
            aday = [k for k in self.kayitlar if all(k[alan[a]] == d for a, d in filtre.items())]
        puan = sorted(((sum(q.get(g, 0) * w for g, w in k["v"].items()), k) for k in aday), key=lambda x: -x[0])
        return [{"id": k["id"], "metin": k["metin"], "skor": round(s, 4), "user_id": k["user_id"],
                 "kapsam": k["kapsam"], "metadata": k["metadata"]} for s, k in puan[:limit]]


def depo_kur(ayar: dict) -> Depo:
    tur = ayar.get("tur", "mem0oss")
    if tur == "mem0oss":
        return Mem0OSSDepo(ayar["mem0"])
    if tur == "bellek":
        return BellekDepo()
    raise ValueError(f"bilinmeyen depo türü: {tur}")


# --- HTTP --------------------------------------------------------------------------

class Gecit:
    def __init__(self, kurum: Kurum, depo: Depo, gunluk: Path | None = None):
        self.kurum, self.depo, self.gunluk = kurum, depo, gunluk
        self._gunluk_kilit = threading.Lock()

    def denetim(self, olay: dict) -> None:
        if not self.gunluk:
            return
        with self._gunluk_kilit, open(self.gunluk, "a", encoding="utf-8") as f:
            f.write(json.dumps({"zaman": time.strftime("%Y-%m-%dT%H:%M:%S"), **olay}, ensure_ascii=False) + "\n")

    def isle(self, yontem: str, yol: str, basliklar, govde: bytes) -> tuple[int, dict]:
        tok = (basliklar.get("Authorization") or "").removeprefix("Token ").strip()
        if not tok or hashlib.sha256(tok.encode()).hexdigest() not in self.kurum.anahtar_sha256:
            return 401, {"hata": "anahtar geçersiz"}
        if yontem == "GET" and yol == "/v1/ping/":
            return 200, {"status": "ok", "kurum_id": self.kurum.kurum_id, "depo_id": self.kurum.depo_id}
        kullanici = (basliklar.get("X-Kovan-Kullanici") or "").strip().lower()
        uye = self.kurum.uye(kullanici)
        if not uye:
            self.denetim({"olay": "red", "neden": "üye değil", "yol": yol})
            return 403, {"hata": "kullanıcı üye değil"}
        try:
            d = json.loads(govde or b"{}")
        except json.JSONDecodeError:
            return 400, {"hata": "JSON bozuk"}
        if yontem == "POST" and yol == "/v1/kayit/":
            return self._kayit(uye, d)
        if yontem == "POST" and yol == "/v1/ara/":
            return self._ara(uye, d)
        return 404, {"hata": "yok"}

    def _kayit(self, uye, d) -> tuple[int, dict]:
        kapsam, tip = str(d.get("kapsam", "")), str(d.get("tip", ""))
        if d.get("user_id", "").lower() != uye.eposta:
            return 403, {"hata": "başkası adına yazılamaz"}
        if kapsam not in uye.kapsamlar():
            self.denetim({"olay": "red", "neden": "kapsam", "kullanici": uye.eposta, "kapsam": kapsam})
            return 403, {"hata": "kapsam bu kişinin sorumluluğunda değil"}
        metin = str(d.get("metin", ""))
        if tip not in TIPLER or not metin.strip() or len(metin) > AZAMI_METIN:
            return 422, {"hata": "tip veya metin geçersiz"}
        metin, n = maskele(metin, self.kurum.ek_maske_desenleri)
        md = {k: v for k, v in (d.get("metadata") or {}).items() if isinstance(v, (str, int, float, bool))}
        md.update(tip=tip, oturum=str(d.get("oturum", ""))[:200], birim=uye.birim, gecit_maskeledi=n)
        kid = self.depo.ekle(metin, uye.eposta, kapsam, uye.birim, md)
        self.denetim({"olay": "kayit", "kullanici": uye.eposta, "kapsam": kapsam, "tip": tip, "uzunluk": len(metin), "id": kid})
        return 200, {"id": kid}

    def _ara(self, uye, d) -> tuple[int, dict]:
        sorgu = str(d.get("sorgu", "")).strip()
        kapsam = d.get("kapsam") or {}
        limit = max(1, min(int(d.get("limit", 8)), 25))
        if not sorgu:
            return 422, {"hata": "sorgu boş"}
        if "kapsam" in kapsam:
            if kapsam["kapsam"] not in uye.kapsamlar():
                return 403, {"hata": "bu kapsamı okuma yetkiniz yok"}
            filtre = {"agent_id": kapsam["kapsam"]}
        elif "birim" in kapsam:
            if kapsam["birim"] != uye.birim:
                return 403, {"hata": "yalnız kendi biriminizi okuyabilirsiniz"}
            filtre = {"run_id": uye.birim}
        else:
            filtre = {"user_id": uye.eposta}
        sonuclar = self.depo.ara(sorgu, filtre, limit)
        self.denetim({"olay": "ara", "kullanici": uye.eposta, "filtre": filtre, "donen": len(sonuclar)})
        return 200, {"sonuclar": sonuclar}


def _isleyici(gecit: Gecit):
    class I(BaseHTTPRequestHandler):
        server_version = "kovan-gecit/0.2"

        def log_message(self, *a):
            pass

        def _yanitla(self, kod: int, veri: dict):
            b = json.dumps(veri, ensure_ascii=False).encode()
            self.send_response(kod)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _calis(self, yontem):
            uzunluk = int(self.headers.get("Content-Length") or 0)
            if uzunluk > AZAMI_GOVDE:
                return self._yanitla(413, {"hata": "gövde çok büyük"})
            govde = self.rfile.read(uzunluk) if uzunluk else b""
            try:
                kod, veri = gecit.isle(yontem, self.path, self.headers, govde)
            except Exception as e:
                gecit.denetim({"olay": "hata", "tur": type(e).__name__})
                kod, veri = 500, {"hata": "iç hata"}
            self._yanitla(kod, veri)

        def do_GET(self):
            self._calis("GET")

        def do_POST(self):
            self._calis("POST")

    return I


def sunucu_kur(ayar: dict, kurum: Kurum | None = None, depo: Depo | None = None) -> ThreadingHTTPServer:
    """ayar: {"dinle": "127.0.0.1:8750", "kurum_dosyasi": "...", "depo": {...}, "gunluk": "..."}"""
    if kurum is None:
        kurum = kurum_cozumle(json.loads(Path(ayar["kurum_dosyasi"]).read_text(encoding="utf-8")),
                              gelistirici=bool(ayar.get("gelistirici")), kaynak=ayar["kurum_dosyasi"])
    depo = depo or depo_kur(ayar.get("depo", {}))
    gecit = Gecit(kurum, depo, Path(ayar["gunluk"]) if ayar.get("gunluk") else None)
    host, port = str(ayar.get("dinle", "127.0.0.1:8750")).rsplit(":", 1)
    s = ThreadingHTTPServer((host, int(port)), _isleyici(gecit))
    s.gecit = gecit  # type: ignore[attr-defined]
    return s
