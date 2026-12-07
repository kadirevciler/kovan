"""mem0'a gitmeden önce sır ve kişisel veri maskeleme.

Hiçbir zaman mem0'a gitmez: parola, API anahtarı, token, özel anahtar, bağlantı dizesi,
IBAN, kart numarası, TCKN. Şüphede maskele.
"""
from __future__ import annotations

import re

_DESENLER: list[tuple[str, re.Pattern]] = [
    ("OZEL_ANAHTAR", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)),
    ("KOVAN_PAKET", re.compile(r"-----BEGIN KOVAN-----.*?-----END KOVAN-----", re.S)),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("API_ANAHTARI", re.compile(
        r"\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}|m0-[A-Za-z0-9_-]{16,}|kb-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}"
        r"|xox[abpr]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|glpat-[A-Za-z0-9_-]{20,})")),
    ("BEARER", re.compile(r"(?i)\b(bearer|token)\s+[A-Za-z0-9._~+/=-]{20,}")),
    ("BAGLANTI_DIZESI", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@]+:[^\s@]+@[^\s]+", re.I)),
    ("ATAMA", re.compile(
        r"(?i)\b([A-Z0-9_]*(?:password|passwd|parola|sifre|şifre|secret|api_?key|token|access_?key)[A-Z0-9_]*)"
        r"(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)")),
    ("IBAN", re.compile(r"\bTR\d{2}(?:\s?\d{4}){5}\s?\d{2}\b", re.I)),
]

_KART = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_TCKN = re.compile(r"\b[1-9]\d{10}\b")


def _luhn(rakamlar: str) -> bool:
    toplam, cift = 0, False
    for c in reversed(rakamlar):
        d = int(c)
        if cift:
            d *= 2
            if d > 9:
                d -= 9
        toplam += d
        cift = not cift
    return toplam % 10 == 0


def _tckn(s: str) -> bool:
    d = [int(c) for c in s]
    if d[10] % 2:
        return False
    on = ((sum(d[0:9:2]) * 7) - sum(d[1:8:2])) % 10
    return on == d[9] and sum(d[:10]) % 10 == d[10]


def maskele(metin: str, ek_desenler: tuple[str, ...] = ()) -> tuple[str, int]:
    sayac = 0

    def degistir(etiket):
        def f(m):
            nonlocal sayac
            sayac += 1
            if etiket == "ATAMA":
                return f"{m.group(1)}{m.group(2)}[MASKE:{etiket}]"
            return f"[MASKE:{etiket}]"
        return f

    for etiket, desen in _DESENLER:
        metin = desen.sub(degistir(etiket), metin)
    for i, d in enumerate(ek_desenler):
        metin = re.sub(d, degistir(f"KURUM{i}"), metin)

    def kart(m):
        nonlocal sayac
        r = re.sub(r"\D", "", m.group(0))
        if 13 <= len(r) <= 19 and _luhn(r):
            sayac += 1
            return "[MASKE:KART]"
        return m.group(0)

    def tckn(m):
        nonlocal sayac
        if _tckn(m.group(0)):
            sayac += 1
            return "[MASKE:TCKN]"
        return m.group(0)

    metin = _KART.sub(kart, metin)
    metin = _TCKN.sub(tckn, metin)
    return metin, sayac
