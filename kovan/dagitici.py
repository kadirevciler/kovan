"""Anahtar dağıtıcısı: kurumun belirlediği mail kutusunu dinler, talebe teslim paketiyle cevap verir.

Yalnız kurum yöneticisinin makinesinde/sunucusunda çalışır. Kurum anahtarı dağıtıcının
anahtar zincirindedir; gönderilmeden önce parmak izi kurum dosyasına karşı kontrol edilir.

Kurallar:
- Konu `<etiket> anahtar talebi <talep_id>` biçiminde olmalı.
- Gönderen kurum alan adında ve üye listesinde olmalı; aksi halde talep reddedilir (cevap yok).
- Teslim yalnız gönderenin kendi adresine gider, CC/BCC yok.
- Aynı kişiye 24 saatte en fazla 3 teslim.
- Günlükte anahtar asla yazılmaz.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from typing import Protocol

from . import anahtar as anahtar_mod
from .config import Kurum, durum_klasoru, json_oku, json_yaz

GUNLUK_SINIR = 3
TALEP_RE_SABLON = r"^\s*(?:(?:re|fw|ynt|ilt)\s*:\s*)*{etiket}\s+anahtar talebi\s+([0-9a-f]{{16}})\s*$"


class Posta(Protocol):
    def okunmamislar(self) -> list[dict]: ...  # [{"id","konu","gonderen"}]
    def gonder(self, kime: str, konu: str, govde: str) -> None: ...
    def okundu(self, mesaj_id: str) -> None: ...


class GraphPosta:
    """Microsoft Graph ile paylaşılan/servis posta kutusu (uygulama izni: Mail.ReadWrite, Mail.Send)."""

    def __init__(self, kurum: Kurum, token: str):
        self.kutu = urllib.parse.quote(kurum.dagitim_adresi)
        self.etiket = kurum.konu_etiketi
        self.token = token

    def _istek(self, yontem: str, yol: str, govde: dict | None = None) -> dict:
        req = urllib.request.Request(
            "https://graph.microsoft.com/v1.0" + yol,
            data=json.dumps(govde).encode() if govde is not None else None,
            method=yontem,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            b = r.read()
            return json.loads(b) if b else {}

    def okunmamislar(self) -> list[dict]:
        filtre = urllib.parse.quote(f"isRead eq false and contains(subject,'{self.etiket}')")
        r = self._istek("GET", f"/users/{self.kutu}/mailFolders/inbox/messages?$filter={filtre}&$top=50&$select=id,subject,from")
        return [
            {"id": m["id"], "konu": m.get("subject", ""), "gonderen": (m.get("from") or {}).get("emailAddress", {}).get("address", "")}
            for m in r.get("value", [])
        ]

    def gonder(self, kime: str, konu: str, govde: str) -> None:
        self._istek("POST", f"/users/{self.kutu}/sendMail", {
            "message": {
                "subject": konu,
                "body": {"contentType": "Text", "content": govde},
                "toRecipients": [{"emailAddress": {"address": kime}}],
            },
            "saveToSentItems": False,
        })

    def okundu(self, mesaj_id: str) -> None:
        self._istek("PATCH", f"/users/{self.kutu}/messages/{urllib.parse.quote(mesaj_id)}", {"isRead": True})


def graph_token(kurum: Kurum, istemci_sirri: str) -> str:
    g = kurum.graph
    for alan in ("tenant_id", "client_id"):
        if not g.get(alan):
            raise RuntimeError(f"kurum dosyasında anahtar_dagitim.graph.{alan} yok")
    veri = urllib.parse.urlencode({
        "client_id": g["client_id"],
        "client_secret": istemci_sirri,
        "scope": "https://graph.microsoft.com/.default",
        "grant_type": "client_credentials",
    }).encode()
    req = urllib.request.Request(f"https://login.microsoftonline.com/{g['tenant_id']}/oauth2/v2.0/token", data=veri)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())["access_token"]


def _gunluk(olay: dict) -> None:
    p = durum_klasoru() / "dagitim-gunlugu.jsonl"
    olay = {"zaman": time.strftime("%Y-%m-%dT%H:%M:%S"), **olay}
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(olay, ensure_ascii=False) + "\n")


def teslim_govdesi(kurum: Kurum, paket: str) -> str:
    return (
        "Kovan kurum anahtarı teslim paketiniz aşağıdadır.\n\n"
        "Kurulum: bu mailin tamamını kopyalayın ve terminalde çalıştırın:\n"
        "    kovan anahtar-yukle\n"
        "ve yapıştırın (bitince Ctrl-D). Paket yalnız talebi oluşturan bilgisayarda ve yalnız sizin\n"
        "adınıza çalışır. Bu maili başkasına iletmeyin; işiniz bitince silin.\n\n"
        f"{paket}\n"
    )


def bir_tur(kurum: Kurum, posta: Posta, kurum_anahtari: str, kuru: bool = False) -> list[dict]:
    """Okunmamış talepleri işler; her talep için sonucu döndürür."""
    anahtar_mod.parmak_izi_kontrol(kurum, kurum_anahtari)
    desen = re.compile(TALEP_RE_SABLON.format(etiket=re.escape(kurum.konu_etiketi)), re.I)
    sayac_yolu = durum_klasoru() / "dagitim-sayac.json"
    sayac: dict = json_oku(sayac_yolu, {})
    simdi = time.time()
    sonuclar = []
    for m in posta.okunmamislar():
        gonderen = m["gonderen"].strip().lower()
        eslesme = desen.match(m["konu"])
        if not eslesme:
            sonuc = {"durum": "yok-sayildi", "neden": "konu biçimi", "gonderen": gonderen}
        elif not kurum.alan_izinli(gonderen) or not kurum.uye(gonderen):
            sonuc = {"durum": "red", "neden": "üye değil", "gonderen": gonderen}
        else:
            gecmis = [t for t in sayac.get(gonderen, []) if simdi - t < 86400]
            if len(gecmis) >= GUNLUK_SINIR:
                sonuc = {"durum": "red", "neden": "günlük sınır", "gonderen": gonderen}
            else:
                talep_id = eslesme.group(1)
                paket = anahtar_mod.paket_olustur(kurum, talep_id, gonderen, kurum_anahtari)
                if not kuru:
                    posta.gonder(gonderen, f"{kurum.konu_etiketi} anahtar teslimi {talep_id}", teslim_govdesi(kurum, paket))
                gecmis.append(simdi)
                sayac[gonderen] = gecmis
                sonuc = {"durum": "teslim" if not kuru else "teslim-kuru", "gonderen": gonderen, "talep": talep_id}
        if not kuru:
            posta.okundu(m["id"])
        _gunluk(sonuc)
        sonuclar.append(sonuc)
    json_yaz(sayac_yolu, sayac)
    return sonuclar
