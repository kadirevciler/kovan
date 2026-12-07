"""Etkileşimli oturumları yakalama: yalnız kişinin kendi sorumluluk kapsamındaki işler.

Hook içinde (hızlı, ağsız):  oturum → kapsam kontrolü → prompt/cevap çiftleri → maskeleme →
  (a) ham tur kaydı giden kutusuna, (b) tur metni oturum defterine (damıtma için).
Ayrı süreçte:  oturum biter/boşta kalır → kişinin kendi aracı damıtır → giden kutusu → geçit.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import anahtar as anahtar_mod
from .config import Kurum, Sorumluluk, Uye, durum_klasoru, json_oku, json_yaz, normal_remote
from .gecit import Gecit, GecitHatasi
from .maske import maskele

KAYIT_DISI = "#kayitdisi"
AZAMI_KARAKTER = 8000
# Damıtma için başlatılan alt araç oturumlarının kendini yeniden yakalamasını engeller.
DAMITMA_ENV = "KOVAN_DAMITMA_SURECI"
KAYNAKLAR = ("claude", "codex", "gemini", "antigravity", "genel")


def alt_surec_mi() -> bool:
    return os.environ.get(DAMITMA_ENV) == "1"


# --- Kimlik ve kapsam ------------------------------------------------------------

def kimlik() -> str | None:
    return json_oku(durum_klasoru() / "kullanici.json", {}).get("eposta")


def kimlik_yaz(eposta: str) -> None:
    json_yaz(durum_klasoru() / "kullanici.json", {"eposta": eposta.lower()})


def git_remotelari(cwd: str) -> list[str]:
    try:
        r = subprocess.run(["git", "-C", cwd, "remote", "-v"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if r.returncode:
        return []
    return sorted({normal_remote(s.split()[1]) for s in r.stdout.splitlines() if len(s.split()) >= 2})


def kapsam_bul(uye: Uye, cwd: str) -> Sorumluluk | None:
    if not cwd:
        return None
    gercek = os.path.realpath(cwd)
    remotlar = set(git_remotelari(gercek))
    for s in uye.sorumluluklar:
        if remotlar & set(s.git):
            return s
        for y in s.yollar:
            y = os.path.realpath(y)
            if gercek == y or gercek.startswith(y + os.sep):
                return s
    return None


# --- Kaynak ayrıştırıcıları --------------------------------------------------------

def _metin(icerik) -> str:
    if isinstance(icerik, str):
        return icerik
    if isinstance(icerik, list):
        return "\n".join(b.get("text", "") for b in icerik if isinstance(b, dict) and b.get("type") == "text").strip()
    return ""


def _sistem_mesaji_mi(m: str) -> bool:
    s = m.lstrip()
    return s.startswith(("<command-", "<local-command", "<system-reminder", "Caveat:")) or not s


def claude_ciftleri(transcript: Path) -> list[dict]:
    """Claude Code JSONL transcript'inden (kullanıcı promptu, asistan cevabı) çiftleri."""
    ciftler: list[dict] = []
    mevcut: dict | None = None
    try:
        satirlar = transcript.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for satir in satirlar:
        try:
            o = json.loads(satir)
        except json.JSONDecodeError:
            continue
        tur, msg = o.get("type"), o.get("message") or {}
        if o.get("isSidechain"):
            continue
        if tur == "user" and not o.get("isMeta"):
            m = _metin(msg.get("content"))
            if m and not _sistem_mesaji_mi(m):
                if mevcut and mevcut["cevap"]:
                    ciftler.append(mevcut)
                mevcut = {"id": o.get("uuid") or hashlib.sha1(m.encode()).hexdigest(), "prompt": m, "cevap": "", "zaman": o.get("timestamp")}
        elif tur == "assistant" and mevcut is not None:
            m = _metin(msg.get("content"))
            if m:
                mevcut["cevap"] = (mevcut["cevap"] + "\n\n" + m).strip()
    if mevcut and mevcut["cevap"]:
        ciftler.append(mevcut)
    return ciftler


def codex_cifti(yuk: dict) -> list[dict]:
    """Codex `notify` yükü: {"type":"agent-turn-complete","turn-id",...}."""
    if yuk.get("type") != "agent-turn-complete":
        return []
    girdiler = yuk.get("input-messages") or []
    prompt = "\n".join(girdiler) if isinstance(girdiler, list) else str(girdiler)
    cevap = yuk.get("last-assistant-message") or ""
    if not prompt or not cevap:
        return []
    return [{"id": str(yuk.get("turn-id") or hashlib.sha1((prompt + cevap).encode()).hexdigest()), "prompt": prompt, "cevap": cevap}]


def genel_cifti(yuk: dict) -> list[dict]:
    """Diğer istemciler: {"session_id","cwd","prompt","response"}."""
    p, c = yuk.get("prompt") or "", yuk.get("response") or ""
    if not p or not c:
        return []
    return [{"id": str(yuk.get("turn_id") or hashlib.sha1((p + c).encode()).hexdigest()), "prompt": p, "cevap": c}]


# --- Klasörler ---------------------------------------------------------------------

def _klasor(ad: str) -> Path:
    p = durum_klasoru() / ad
    p.mkdir(exist_ok=True)
    return p


def _anahtar(kaynak: str, oturum: str) -> str:
    return hashlib.sha1(f"{kaynak}:{oturum}".encode()).hexdigest()


def giden_yaz(kayit: dict) -> None:
    ad = f"{int(time.time() * 1000)}-{hashlib.sha1(json.dumps(kayit, sort_keys=True).encode()).hexdigest()[:10]}.json"
    json_yaz(_klasor("giden") / ad, kayit)


# --- Kuyruğa alma ------------------------------------------------------------------

def kuyruga_al(kurum: Kurum, kaynak: str, oturum: str, cwd: str, ciftler: list[dict]) -> dict:
    """Ağ kullanmaz. Döndürür: {'durum', 'eklenen', 'sorumluluk'?}."""
    eposta = kimlik()
    if not eposta:
        return {"durum": "kimlik-yok", "eklenen": 0}
    uye = kurum.uye(eposta)
    if not uye:
        return {"durum": "uye-degil", "eklenen": 0}
    sor = kapsam_bul(uye, cwd)
    if not sor:
        return {"durum": "kapsam-disi", "eklenen": 0}

    k = _anahtar(kaynak, oturum)
    defter_yolu = _klasor("oturumlar") / f"{k}.json"
    defter = json_oku(defter_yolu, None) or {
        "kaynak": kaynak, "oturum": oturum, "eposta": eposta, "birim": uye.birim,
        "kapsam": uye.kapsam_id(sor), "sorumluluk": sor.id, "repo": (git_remotelari(cwd) or [""])[0],
        "turlar": [], "gorulen": [], "bitti": False, "deneme": 0,
    }
    gorulen = set(defter["gorulen"])
    eklenen = 0
    for c in ciftler:
        if c["id"] in gorulen:
            continue
        gorulen.add(c["id"])
        if KAYIT_DISI in c["prompt"]:
            continue
        prompt, n1 = maskele(c["prompt"][:AZAMI_KARAKTER], kurum.ek_maske_desenleri)
        cevap, n2 = maskele(c["cevap"][:AZAMI_KARAKTER], kurum.ek_maske_desenleri)
        zaman = c.get("zaman") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        defter["turlar"].append({"prompt": prompt, "cevap": cevap, "zaman": zaman})
        if kurum.damitma.ham_tur:
            giden_yaz({
                "user_id": eposta, "kapsam": defter["kapsam"], "birim": uye.birim, "oturum": oturum, "tip": "tur",
                "metin": f"Soru: {prompt}\n\nCevap: {cevap}",
                "metadata": {"kaynak": kaynak, "sorumluluk": sor.id, "repo": defter["repo"], "tur_id": c["id"],
                             "zaman": zaman, "maskelenen": n1 + n2},
            })
        eklenen += 1
    defter["gorulen"] = sorted(gorulen)
    defter["son"] = time.time()
    json_yaz(defter_yolu, defter)
    return {"durum": "tamam", "eklenen": eklenen, "sorumluluk": sor.id}


def oturumu_bitir(kaynak: str, oturum: str) -> None:
    p = durum_klasoru() / "oturumlar" / f"{_anahtar(kaynak, oturum)}.json"
    d = json_oku(p, None)
    if d is not None:
        d["bitti"] = True
        json_yaz(p, d)


# --- Gönderim ----------------------------------------------------------------------

class Kilit:
    def __init__(self, ad: str, bayat_sn: int = 600):
        self.p, self.bayat, self.alindi = durum_klasoru() / ad, bayat_sn, False

    def __enter__(self):
        try:
            if self.p.exists() and time.time() - self.p.stat().st_mtime > self.bayat:
                self.p.unlink()
            os.close(os.open(self.p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            self.alindi = True
        except FileExistsError:
            pass
        return self

    def __exit__(self, *a):
        if self.alindi:
            self.p.unlink(missing_ok=True)


def gonder(kurum: Kurum, istemci: Gecit | None = None) -> dict:
    istemci = istemci or Gecit(kurum)
    sonuc = {"gonderilen": 0, "bekleyen": 0, "hata": None}
    with Kilit("gonder.kilit") as k:
        if not k.alindi:
            sonuc["hata"] = "başka bir gönderim sürüyor"
            return sonuc
        dosyalar = sorted(_klasor("giden").glob("*.json"))
        if not dosyalar:
            return sonuc
        try:
            anahtar = anahtar_mod.kullanilabilir_anahtar(kurum, istemci)
        except (anahtar_mod.AnahtarHatasi, GecitHatasi) as e:
            sonuc["hata"], sonuc["bekleyen"] = str(e), len(dosyalar)
            return sonuc
        for i, d in enumerate(dosyalar):
            kayit = json_oku(d, None)
            if kayit is None:
                d.unlink(missing_ok=True)
                continue
            try:
                istemci.kaydet(anahtar, kayit)
            except GecitHatasi as e:
                if e.durum in (401, 403):
                    (durum_klasoru() / "ping.json").unlink(missing_ok=True)
                if e.durum in (400, 422):  # geçit bu kaydı hiç kabul etmeyecek
                    d.rename(d.with_suffix(".red"))
                    continue
                sonuc["hata"], sonuc["bekleyen"] = str(e), len(dosyalar) - i
                return sonuc
            d.unlink(missing_ok=True)
            sonuc["gonderilen"] += 1
    return sonuc


def arka_planda(*komut: str) -> None:
    """Hook'u bekletmeden ayrı süreçte `kovan <komut>` başlatır."""
    arg = [sys.executable, str(Path(__file__).resolve().parent.parent / "kovan.py"), *komut]
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000008 | 0x00000200
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(arg, **kw)
    except OSError:
        pass
