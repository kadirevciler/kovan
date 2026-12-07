"""Kurum anahtarının üretimi, talebi, teslimi, saklanması ve doğrulanması.

Kurum anahtarı (`kb-...`) hafıza geçidine erişimin tek anahtarıdır; kurum yöneticisi üretir.
Üç kilit:
1. Parmak izi: anahtarın SHA-256'sı kurum dosyasındaki `hafiza.anahtar_sha256` listesinde olmalı.
2. Geçit: `/v1/ping/` cevabındaki kurum_id ve depo_id kurum dosyasıyla aynı olmalı; kişi kendi
   kurduğu bir sunucuyu kurumunki diye gösteremez (host da kurum dosyasında sabittir).
3. Kanal: anahtar yalnız kurumun belirlediği adrese gönderilen talebe karşılık, talep kimliğine
   ve talep eden kişiye bağlı bir teslim paketiyle gelir.

Ortam değişkeni hiçbir koşulda anahtar kaynağı olarak okunmaz.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.parse import quote

from .config import Kurum, durum_klasoru, json_oku, json_yaz

KEYCHAIN_SERVIS = "kovan"
PAKET_BASLA = "-----BEGIN KOVAN-----"
PAKET_BITIR = "-----END KOVAN-----"
PING_GECERLILIK_SN = 24 * 3600
TALEP_OMRU_SN = 7 * 24 * 3600


class AnahtarHatasi(Exception):
    pass


def anahtar_uret() -> str:
    return "kb-" + secrets.token_urlsafe(32)


def parmak_izi(anahtar: str) -> str:
    return hashlib.sha256(anahtar.strip().encode("utf-8")).hexdigest()


def parmak_izi_kontrol(kurum: Kurum, anahtar: str) -> None:
    if parmak_izi(anahtar) not in kurum.anahtar_sha256:
        raise AnahtarHatasi(
            "Bu anahtar Kovan kurum anahtarı değil. Kişisel anahtarlar kullanılamaz; "
            "anahtarı yalnız 'kovan anahtar-iste' ile talep edin."
        )


# --- Talep -----------------------------------------------------------------------

def talep_olustur(kurum: Kurum, eposta: str) -> dict:
    eposta = eposta.strip().lower()
    if not kurum.alan_izinli(eposta):
        raise AnahtarHatasi(f"{eposta} kurum alan adlarından birinde değil.")
    if not kurum.uye(eposta):
        raise AnahtarHatasi(f"{eposta} Kovan üye listesinde yok. Birim yöneticinizden sizi eklemesini isteyin.")
    talep = {"id": secrets.token_hex(8), "eposta": eposta, "zaman": int(time.time())}
    json_yaz(durum_klasoru() / "talep.json", talep)
    return talep


def talep_konusu(kurum: Kurum, talep_id: str) -> str:
    return f"{kurum.konu_etiketi} anahtar talebi {talep_id}"


def talep_mailto(kurum: Kurum, talep: dict) -> str:
    govde = (
        "Kovan kurum anahtarı talep ediyorum.\n"
        f"Talep kimliği: {talep['id']}\nE-posta: {talep['eposta']}\n"
        "Bu maili değiştirmeden gönderin."
    )
    return f"mailto:{kurum.dagitim_adresi}?subject={quote(talep_konusu(kurum, talep['id']))}&body={quote(govde)}"


def mail_istemcisini_ac(url: str) -> bool:
    try:
        if sys.platform == "darwin":
            subprocess.run(["open", url], check=True, timeout=10)
        elif sys.platform == "win32":
            os.startfile(url)  # type: ignore[attr-defined]
        else:
            subprocess.run(["xdg-open", url], check=True, timeout=10)
        return True
    except Exception:
        return False


# --- Teslim paketi -----------------------------------------------------------------

def paket_olustur(kurum: Kurum, talep_id: str, kime: str, anahtar: str) -> str:
    parmak_izi_kontrol(kurum, anahtar)  # dağıtıcı sabitlenmemiş anahtarı asla göndermez
    veri = {
        "v": 2,
        "talep": talep_id,
        "kime": kime.lower(),
        "anahtar": anahtar.strip(),
        "kurum_id": kurum.kurum_id,
        "depo_id": kurum.depo_id,
        "verildi": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    b64 = base64.b64encode(json.dumps(veri).encode()).decode()
    return "\n".join([PAKET_BASLA, *[b64[i : i + 64] for i in range(0, len(b64), 64)], PAKET_BITIR])


def paket_coz(metin: str) -> dict:
    try:
        bas = metin.index(PAKET_BASLA) + len(PAKET_BASLA)
        son = metin.index(PAKET_BITIR, bas)
    except ValueError as e:
        raise AnahtarHatasi("Metinde Kovan teslim paketi bulunamadı.") from e
    try:
        return json.loads(base64.b64decode("".join(metin[bas:son].split()), validate=True))
    except Exception as e:
        raise AnahtarHatasi("Teslim paketi bozuk.") from e


def paket_dogrula(kurum: Kurum, paket: dict) -> dict:
    talep = json_oku(durum_klasoru() / "talep.json", None)
    if not talep:
        raise AnahtarHatasi("Bekleyen talep yok. Önce 'kovan anahtar-iste' çalıştırın.")
    if time.time() - talep["zaman"] > TALEP_OMRU_SN:
        raise AnahtarHatasi("Talebin süresi doldu. Yeniden talep edin.")
    if paket.get("talep") != talep["id"]:
        raise AnahtarHatasi("Paket bu bilgisayardaki talebe ait değil.")
    if str(paket.get("kime", "")).lower() != talep["eposta"]:
        raise AnahtarHatasi("Paket başka bir kişiye verilmiş.")
    if paket.get("kurum_id") != kurum.kurum_id or paket.get("depo_id") != kurum.depo_id:
        raise AnahtarHatasi("Paket kurumun hafıza deposuna ait değil.")
    parmak_izi_kontrol(kurum, paket.get("anahtar", ""))
    return talep


# --- Saklama -----------------------------------------------------------------------

def _hesap(kurum: Kurum) -> str:
    return f"{kurum.kurum_id}/{kurum.depo_id}"


def _dosya():
    return durum_klasoru() / "anahtar.gizli"


def _keychain(kurum: Kurum) -> bool:
    return sys.platform == "darwin" and bool(shutil.which("security")) and not kurum.gelistirici


def _secret_tool(kurum: Kurum) -> bool:
    return sys.platform.startswith("linux") and bool(shutil.which("secret-tool")) and not kurum.gelistirici


def sakla(kurum: Kurum, anahtar: str) -> str:
    anahtar = anahtar.strip()
    if _keychain(kurum):
        subprocess.run(["security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVIS, "-a", _hesap(kurum), "-w", anahtar],
                       check=True, capture_output=True, timeout=15)
        return "macOS Anahtar Zinciri"
    if _secret_tool(kurum):
        subprocess.run(["secret-tool", "store", "--label=Kovan", "service", KEYCHAIN_SERVIS, "account", _hesap(kurum)],
                       input=anahtar.encode(), check=True, capture_output=True, timeout=15)
        return "Secret Service"
    fd = os.open(_dosya(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(anahtar)
    return str(_dosya())


def oku(kurum: Kurum) -> str | None:
    if _keychain(kurum):
        r = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVIS, "-a", _hesap(kurum), "-w"],
                           capture_output=True, text=True, timeout=15)
        return (r.stdout.strip() or None) if r.returncode == 0 else None
    if _secret_tool(kurum):
        r = subprocess.run(["secret-tool", "lookup", "service", KEYCHAIN_SERVIS, "account", _hesap(kurum)],
                           capture_output=True, text=True, timeout=15)
        return (r.stdout.strip() or None) if r.returncode == 0 else None
    try:
        return _dosya().read_text().strip() or None
    except OSError:
        return None


def sil(kurum: Kurum) -> None:
    if _keychain(kurum):
        subprocess.run(["security", "delete-generic-password", "-s", KEYCHAIN_SERVIS, "-a", _hesap(kurum)], capture_output=True)
    if _secret_tool(kurum):
        subprocess.run(["secret-tool", "clear", "service", KEYCHAIN_SERVIS, "account", _hesap(kurum)], capture_output=True)
    for p in (_dosya(), durum_klasoru() / "ping.json"):
        try:
            p.unlink()
        except OSError:
            pass


# --- Her kullanımda doğrulama ------------------------------------------------------

def hesap_dogrula(kurum: Kurum, anahtar: str, istemci, zorla: bool = False) -> None:
    """Parmak izi her çağrıda; geçit ping'i 24 saatte bir (veya zorla) kontrol edilir."""
    parmak_izi_kontrol(kurum, anahtar)
    onbellek = durum_klasoru() / "ping.json"
    pi = parmak_izi(anahtar)
    kayit = json_oku(onbellek, {})
    if not zorla and kayit.get("parmak") == pi and time.time() - kayit.get("zaman", 0) < PING_GECERLILIK_SN:
        return
    cevap = istemci.ping(anahtar)
    if cevap.get("kurum_id") != kurum.kurum_id or cevap.get("depo_id") != kurum.depo_id:
        raise AnahtarHatasi("Bağlanılan sunucu kurumun hafıza geçidi değil. Kullanılmayacak.")
    json_yaz(onbellek, {"parmak": pi, "zaman": int(time.time())})


def kullanilabilir_anahtar(kurum: Kurum, istemci) -> str:
    anahtar = oku(kurum)
    if not anahtar:
        raise AnahtarHatasi("Kurum anahtarı yüklü değil. 'kovan anahtar-iste' ile talep edin.")
    hesap_dogrula(kurum, anahtar, istemci)
    return anahtar
