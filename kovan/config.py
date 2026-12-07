"""Kurum yapılandırması: tek hafıza geçidi, sabitlenmiş kurum anahtarı, üyeler, damıtma.

Kurum yapılandırması kullanıcının düzenleyebileceği bir dosya değildir. BT/MDM tarafından
yönetici (root/SYSTEM) sahipliğinde bir sistem yoluna konur. İstemci bu dosyanın sahibini
ve yazma izinlerini kontrol eder; kullanıcıya yazılabilir bir kurum dosyasını reddeder.
Böylece kişi kendi hafıza sunucusunu ya da kendi anahtarını "kurumunki" diye tanımlayamaz.
"""
from __future__ import annotations

import json
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

SURUM = 2

YONETILEN_YOLLAR = {
    "darwin": [Path("/Library/Application Support/Kovan/kurum.json")],
    "linux": [Path("/etc/kovan/kurum.json")],
    "win32": [Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Kovan" / "kurum.json"],
}

GELISTIRICI_ENV = "KOVAN_GELISTIRICI"
GELISTIRICI_YOL_ENV = "KOVAN_KURUM_DOSYASI"

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Kişinin kendi aracı ile damıtma. "{ISTEM}" varsa istem argüman olarak verilir; yoksa stdin'den.
VARSAYILAN_DAMITICILAR: dict[str, list[str]] = {
    "claude": ["claude", "-p", "--model", "haiku", "--no-session-persistence", "--strict-mcp-config"],
    "codex": ["codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only"],
    "gemini": ["gemini", "--skip-trust", "--approval-mode", "plan", "-p", "Aşağıdaki talimata uy."],
    "antigravity": ["agy", "--mode", "plan", "-p", "{ISTEM}"],
}


class YapilandirmaHatasi(Exception):
    """Kurum yapılandırması eksik, bozuk veya güvenilmez."""


@dataclass(frozen=True)
class Sorumluluk:
    id: str
    git: tuple[str, ...] = ()
    yollar: tuple[str, ...] = ()


@dataclass(frozen=True)
class Uye:
    eposta: str
    birim: str
    yonetici: str
    sorumluluklar: tuple[Sorumluluk, ...]

    def kapsam_id(self, sor: Sorumluluk) -> str:
        return f"{self.birim}:{sor.id}"

    def kapsamlar(self) -> set[str]:
        return {self.kapsam_id(s) for s in self.sorumluluklar}


@dataclass(frozen=True)
class Damitma:
    acik: bool = True
    ham_tur: bool = True
    bosta_dakika: int = 30
    azami_karakter: int = 40000
    azami_madde: int = 5
    zaman_asimi_sn: int = 180
    komutlar: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Kurum:
    kurum: str
    host: str
    kurum_id: str
    depo_id: str
    anahtar_sha256: frozenset[str]
    dagitim_adresi: str
    konu_etiketi: str
    izinli_alan_adlari: tuple[str, ...]
    uyeler: dict[str, Uye]
    damitma: Damitma
    ek_maske_desenleri: tuple[str, ...] = ()
    graph: dict = field(default_factory=dict)
    gelistirici: bool = False
    kaynak: str = ""

    def uye(self, eposta: str) -> Uye | None:
        return self.uyeler.get((eposta or "").strip().lower())

    def alan_izinli(self, eposta: str) -> bool:
        return eposta.rsplit("@", 1)[-1].lower() in self.izinli_alan_adlari


def _gelistirici_modu() -> bool:
    return os.environ.get(GELISTIRICI_ENV) == "1"


def _guvenilir_mi(yol: Path) -> tuple[bool, str]:
    """Dosya ve üst klasörü yönetici sahipliğinde ve kullanıcıya yazılamaz mı?"""
    if sys.platform == "win32":
        return (not os.access(yol, os.W_OK), "kullanıcı yazabiliyor")
    for p in (yol, yol.parent):
        st = p.stat()
        if st.st_uid != 0:
            return False, f"{p} root sahipliğinde değil"
        if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return False, f"{p} grup/diğerlerine yazılabilir"
    return True, ""


def kurum_yolu() -> tuple[Path, bool]:
    if _gelistirici_modu() and os.environ.get(GELISTIRICI_YOL_ENV):
        return Path(os.environ[GELISTIRICI_YOL_ENV]), True
    for p in YONETILEN_YOLLAR.get(sys.platform, YONETILEN_YOLLAR["linux"]):
        if p.exists():
            return p, False
    raise YapilandirmaHatasi(
        "Kurum yapılandırması bulunamadı. BT ekibinden Kovan kurum dosyasının "
        "yüklenmesini isteyin (kendi dosyanızı oluşturmayın)."
    )


def _normal_remote(r: str) -> str:
    """git@github.com:ornek/x.git, https://github.com/ornek/x → github.com/ornek/x"""
    r = r.strip().lower()
    r = re.sub(r"^(https?|ssh|git)://", "", r)
    r = re.sub(r"^[^@/]+@", "", r)
    r = r.replace(":", "/", 1) if re.match(r"^[^/]+:[^/]", r) else r
    r = r.rstrip("/")
    return r[:-4] if r.endswith(".git") else r


normal_remote = _normal_remote


def _uye_oku(eposta: str, d: dict) -> Uye:
    sor = tuple(
        Sorumluluk(
            id=str(s["id"]),
            git=tuple(_normal_remote(g) for g in s.get("git", [])),
            yollar=tuple(str(Path(y).expanduser()) for y in s.get("yollar", [])),
        )
        for s in d.get("sorumluluklar", [])
    )
    return Uye(eposta=eposta.lower(), birim=str(d.get("birim", "")), yonetici=str(d.get("yonetici", "")).lower(), sorumluluklar=sor)


def kurum_cozumle(d: dict, gelistirici: bool = False, kaynak: str = "") -> Kurum:
    if d.get("surum") != SURUM:
        raise YapilandirmaHatasi(f"Desteklenmeyen kurum dosyası sürümü: {d.get('surum')} (beklenen {SURUM})")
    h = d.get("hafiza") or {}
    host = str(h.get("host", "")).rstrip("/")
    u = urlparse(host)
    if gelistirici:
        if u.hostname not in ("127.0.0.1", "localhost"):
            raise YapilandirmaHatasi("Geliştirici modu yalnız yerel hafıza geçidiyle çalışır.")
    elif u.scheme != "https":
        raise YapilandirmaHatasi("hafiza.host https olmalı.")
    parmak = frozenset(str(x).lower() for x in h.get("anahtar_sha256", []))
    if not parmak or not all(SHA256_RE.match(x) for x in parmak):
        raise YapilandirmaHatasi("hafiza.anahtar_sha256 en az bir geçerli SHA-256 içermeli.")
    for alan in ("kurum_id", "depo_id"):
        if not h.get(alan):
            raise YapilandirmaHatasi(f"hafiza.{alan} zorunlu.")
    dg = d.get("anahtar_dagitim") or {}
    adres = str(dg.get("adres", "")).lower()
    if "@" not in adres:
        raise YapilandirmaHatasi("anahtar_dagitim.adres zorunlu.")
    dm = d.get("damitma") or {}
    komutlar = {**VARSAYILAN_DAMITICILAR, **{k: list(v) for k, v in (dm.get("komutlar") or {}).items()}}
    damitma = Damitma(
        acik=bool(dm.get("acik", True)),
        ham_tur=bool(dm.get("ham_tur", True)),
        bosta_dakika=int(dm.get("bosta_dakika", 30)),
        azami_karakter=int(dm.get("azami_karakter", 40000)),
        azami_madde=int(dm.get("azami_madde", 5)),
        zaman_asimi_sn=int(dm.get("zaman_asimi_sn", 180)),
        komutlar=komutlar,
    )
    return Kurum(
        kurum=str(d.get("kurum", "")),
        host=host,
        kurum_id=str(h["kurum_id"]),
        depo_id=str(h["depo_id"]),
        anahtar_sha256=parmak,
        dagitim_adresi=adres,
        konu_etiketi=str(dg.get("konu_etiketi", "[KOVAN]")),
        izinli_alan_adlari=tuple(a.lower() for a in dg.get("izinli_alan_adlari", [])),
        uyeler={e.lower(): _uye_oku(e, v) for e, v in (d.get("uyeler") or {}).items()},
        damitma=damitma,
        ek_maske_desenleri=tuple(d.get("ek_maske_desenleri", [])),
        graph=dict(dg.get("graph") or {}),
        gelistirici=gelistirici,
        kaynak=kaynak,
    )


def kurum_oku(yol: Path | None = None) -> Kurum:
    gelistirici = False
    if yol is None:
        yol, gelistirici = kurum_yolu()
    if not gelistirici:
        ok, neden = _guvenilir_mi(yol)
        if not ok:
            raise YapilandirmaHatasi(f"Kurum dosyası güvenilir değil ({neden}). Dosyayı yalnız BT yönetir.")
    try:
        d = json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise YapilandirmaHatasi(f"Kurum dosyası okunamadı: {e}") from e
    return kurum_cozumle(d, gelistirici, str(yol))


# --- Kullanıcı durumu -------------------------------------------------------------

def durum_klasoru() -> Path:
    p = Path(os.environ.get("KOVAN_DURUM", Path.home() / ".kovan"))
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def json_oku(p: Path, varsayilan):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return varsayilan


def json_yaz(p: Path, veri) -> None:
    gecici = p.with_suffix(p.suffix + ".tmp")
    gecici.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(gecici, 0o600)
    except OSError:
        pass
    os.replace(gecici, p)
