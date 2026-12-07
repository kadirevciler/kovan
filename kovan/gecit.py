"""Hafıza geçidi istemcisi (yalnız standart kütüphane).

Geçit, kurumun kendi sunucusunda mem0 açık kaynak + yerel gömme modeliyle çalışır.
Uç noktalar:
  GET  /v1/ping/   geçidin kurum_id / depo_id bilgisi
  POST /v1/kayit/  bir kayıt (ham tur veya damıtılmış madde)
  POST /v1/ara/    anlamsal arama (kişi, sorumluluk veya birim kapsamında)
Başlıklar: `Authorization: Token <kurum anahtarı>`, `X-Kovan-Kullanici: <e-posta>`.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .config import Kurum

ZAMAN_ASIMI = 15


class GecitHatasi(Exception):
    def __init__(self, mesaj: str, durum: int | None = None):
        super().__init__(mesaj)
        self.durum = durum


class Gecit:
    def __init__(self, kurum: Kurum, zaman_asimi: float = ZAMAN_ASIMI):
        self.kurum = kurum
        self.host = kurum.host
        self.zaman_asimi = zaman_asimi

    def _istek(self, anahtar: str, yontem: str, yol: str, govde: dict | None = None, kullanici: str = "") -> dict | list:
        req = urllib.request.Request(
            self.host + yol,
            data=json.dumps(govde).encode() if govde is not None else None,
            method=yontem,
            headers={
                "Authorization": f"Token {anahtar}",
                "X-Kovan-Kullanici": kullanici,
                "Content-Type": "application/json",
                "User-Agent": "kovan/0.2",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.zaman_asimi) as r:
                b = r.read()
                return json.loads(b) if b else {}
        except urllib.error.HTTPError as e:
            raise GecitHatasi(f"geçit {yontem} {yol} -> HTTP {e.code}", e.code) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise GecitHatasi(f"hafıza geçidine ulaşılamadı: {e}") from None

    def ping(self, anahtar: str) -> dict:
        return self._istek(anahtar, "GET", "/v1/ping/")

    def kaydet(self, anahtar: str, kayit: dict) -> dict:
        return self._istek(anahtar, "POST", "/v1/kayit/", kayit, kullanici=kayit.get("user_id", ""))

    def ara(self, anahtar: str, kullanici: str, sorgu: str, kapsam: dict, limit: int = 8) -> list[dict]:
        r = self._istek(anahtar, "POST", "/v1/ara/", {"sorgu": sorgu, "kapsam": kapsam, "limit": limit}, kullanici=kullanici)
        return r.get("sonuclar", []) if isinstance(r, dict) else r
