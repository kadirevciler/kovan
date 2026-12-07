"""Uçtan uca testler: gerçek Kovan geçidi (bellek deposuyla), sahte posta kutusu, sahte damıtıcı araç.
Ağ dışına çıkılmaz; model çağrılmaz."""
from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kovan import anahtar as A  # noqa: E402
from kovan import dagitici as D  # noqa: E402
from kovan import damit as DM  # noqa: E402
from kovan import yakala as Y  # noqa: E402
from kovan.cli import ana  # noqa: E402
from kovan.config import YapilandirmaHatasi, kurum_cozumle, kurum_oku  # noqa: E402
from kovan.gecit import Gecit, GecitHatasi  # noqa: E402
from kovan.maske import maskele  # noqa: E402
from kovan.sunucu import BellekDepo, sunucu_kur  # noqa: E402

KURUM_ANAHTARI = A.anahtar_uret()
YABANCI_ANAHTAR = A.anahtar_uret()


def calistir(*arg, stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    eski = sys.stdin
    sys.stdin = io.StringIO(stdin)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            kod = ana(list(arg))
    finally:
        sys.stdin = eski
    return kod, out.getvalue(), err.getvalue()


class SahtePosta:
    def __init__(self, mesajlar):
        self.mesajlar, self.giden, self.okunan = mesajlar, [], []

    def okunmamislar(self):
        return [m for m in self.mesajlar if m["id"] not in self.okunan]

    def gonder(self, kime, konu, govde):
        self.giden.append((kime, konu, govde))

    def okundu(self, mid):
        self.okunan.append(mid)


SAHTE_DAMITICI = r'''#!/usr/bin/env python3
import sys, json, os
girdi = sys.stdin.read() if len(sys.argv) < 2 else sys.argv[-1]
open(os.environ["KOVAN_TEST_DAMIT_GIRDI"], "w").write(json.dumps({"girdi": girdi, "env": os.environ.get("KOVAN_DAMITMA_SURECI"), "cwd": os.getcwd()}))
print("Tamam, maddeler:")
print(json.dumps([
  {"tur": "karar", "metin": "MeetWith deploy öncesi duman testi zorunlu; parola=gizli123 kullanıldı."},
  {"tur": "sorun", "metin": "Bağlantı havuzu 20'de doluyor, 50'ye çıkarıldı."},
  {"tur": "bilinmeyen", "metin": "Bu madde türü geçersiz olduğu için atılmalı."}
], ensure_ascii=False))
'''


class Temel(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "meetwith"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "remote", "add", "origin", "git@github.com:Ornek/MeetWith.git"], cwd=self.repo, check=True)
        self.disari = self.tmp / "kisisel"
        self.disari.mkdir()
        damitici = self.tmp / "sahte_damitici.py"
        damitici.write_text(SAHTE_DAMITICI)
        damitici.chmod(damitici.stat().st_mode | stat.S_IEXEC)
        self.damit_girdi = self.tmp / "damit_girdi.json"

        self.kurum_veri = {
            "surum": 2, "kurum": "Örnek A.Ş.",
            "hafiza": {"host": "http://127.0.0.1:0", "kurum_id": "ornek", "depo_id": "ana",
                       "anahtar_sha256": [A.parmak_izi(KURUM_ANAHTARI)]},
            "anahtar_dagitim": {"adres": "anahtar@ornek.com", "konu_etiketi": "[KOVAN]", "izinli_alan_adlari": ["ornek.com"]},
            "damitma": {"bosta_dakika": 30, "komutlar": {"claude": [str(damitici)], "codex": [str(damitici), "{ISTEM}"]}},
            "uyeler": {
                "ayse@ornek.com": {"birim": "urun", "yonetici": "mehmet@ornek.com",
                                   "sorumluluklar": [{"id": "meetwith", "git": ["https://github.com/ornek/meetwith"]}]},
                "can@ornek.com": {"birim": "urun", "yonetici": "mehmet@ornek.com",
                                  "sorumluluklar": [{"id": "mercury", "git": ["github.com/ornek/mercury"]}]},
                "deniz@ornek.com": {"birim": "satis", "yonetici": "zeynep@ornek.com", "sorumluluklar": [{"id": "crm"}]},
            },
        }
        # geçidi gerçek HTTP sunucusu olarak başlat
        self.depo = BellekDepo()
        kurum_s = kurum_cozumle(self.kurum_veri, gelistirici=True)
        self.sunucu = sunucu_kur({"dinle": "127.0.0.1:0", "gunluk": str(self.tmp / "denetim.jsonl")}, kurum=kurum_s, depo=self.depo)
        threading.Thread(target=self.sunucu.serve_forever, daemon=True).start()
        self.kurum_veri["hafiza"]["host"] = f"http://127.0.0.1:{self.sunucu.server_port}"
        self.kurum_yolu = self.tmp / "kurum.json"
        self.kurum_yolu.write_text(json.dumps(self.kurum_veri))

        self.env = {"KOVAN_GELISTIRICI": "1", "KOVAN_KURUM_DOSYASI": str(self.kurum_yolu),
                    "KOVAN_DURUM": str(self.tmp / "durum"), "KOVAN_TEST_DAMIT_GIRDI": str(self.damit_girdi)}
        self._eski = {k: os.environ.get(k) for k in [*self.env, "MEM0_API_KEY", Y.DAMITMA_ENV]}
        os.environ.update(self.env)
        os.environ.pop("MEM0_API_KEY", None)
        os.environ.pop(Y.DAMITMA_ENV, None)
        self.kurum = kurum_oku()

    def tearDown(self):
        self.sunucu.shutdown()
        self.sunucu.server_close()
        for k, v in self._eski.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def anahtar_al(self, eposta="ayse@ornek.com") -> str:
        calistir("anahtar-iste", "--eposta", eposta, "--acma")
        talep = json.loads((self.tmp / "durum" / "talep.json").read_text())["id"]
        posta = SahtePosta([{"id": "1", "konu": f"[KOVAN] anahtar talebi {talep}", "gonderen": eposta}])
        D.bir_tur(self.kurum, posta, KURUM_ANAHTARI)
        return posta.giden[0][2]

    def kurulu(self, eposta="ayse@ornek.com"):
        kod, _, err = calistir("anahtar-yukle", stdin=self.anahtar_al(eposta))
        self.assertEqual(kod, 0, err)

    def transcript(self, *ciftler) -> Path:
        p = self.tmp / f"t{len(list(self.tmp.glob('t*.jsonl')))}.jsonl"
        satirlar = []
        for i, (soru, cevap) in enumerate(ciftler):
            satirlar += [
                {"type": "user", "uuid": f"u{i}", "message": {"role": "user", "content": soru}},
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}},
                {"type": "user", "message": {"content": [{"type": "tool_result", "content": "çıktı"}]}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": cevap}]}},
            ]
        p.write_text("\n".join(json.dumps(s) for s in satirlar))
        return p

    def yakala(self, t: Path, oturum="s1", cwd=None, *ek):
        yuk = json.dumps({"session_id": oturum, "transcript_path": str(t), "cwd": str(cwd or self.repo)})
        return calistir("yakala", "--kaynak", "claude", "--arka-plan-yok", "--ayrinti", *ek, stdin=yuk)

    def kayitlar(self, tip=None):
        return [k for k in self.depo.kayitlar if tip is None or k["metadata"]["tip"] == tip]


class KurumDosyasi(Temel):
    def test_kullaniciya_ait_kurum_dosyasi_reddedilir(self):
        os.environ.pop("KOVAN_GELISTIRICI")
        with self.assertRaises(YapilandirmaHatasi):
            kurum_oku(self.kurum_yolu)

    def test_gelistirici_modu_uzak_sunucuya_yazamaz(self):
        d = json.loads(self.kurum_yolu.read_text())
        d["hafiza"]["host"] = "https://kendi-sunucum.example"
        self.kurum_yolu.write_text(json.dumps(d))
        with self.assertRaises(YapilandirmaHatasi):
            kurum_oku()

    def test_gelistirici_degiskeni_olmadan_ozel_yol_yok_sayilir(self):
        os.environ.pop("KOVAN_GELISTIRICI")
        with self.assertRaises(YapilandirmaHatasi):
            kurum_oku()


class AnahtarKilidi(Temel):
    def test_uctan_uca_teslim_ve_yukleme(self):
        self.kurulu()
        self.assertEqual(A.oku(self.kurum), KURUM_ANAHTARI)
        self.assertEqual(Y.kimlik(), "ayse@ornek.com")

    def test_kisisel_anahtar_paket_icinde_bile_reddedilir(self):
        import base64
        calistir("anahtar-iste", "--eposta", "ayse@ornek.com", "--acma")
        talep = json.loads((self.tmp / "durum" / "talep.json").read_text())["id"]
        sahte = {"talep": talep, "kime": "ayse@ornek.com", "anahtar": YABANCI_ANAHTAR, "kurum_id": "ornek", "depo_id": "ana"}
        metin = A.PAKET_BASLA + "\n" + base64.b64encode(json.dumps(sahte).encode()).decode() + "\n" + A.PAKET_BITIR
        kod, _, err = calistir("anahtar-yukle", stdin=metin)
        self.assertEqual(kod, 2)
        self.assertIn("kurum anahtarı değil", err)
        self.assertIsNone(A.oku(self.kurum))

    def test_dagitici_sabitlenmemis_anahtari_gondermez(self):
        with self.assertRaises(A.AnahtarHatasi):
            D.bir_tur(self.kurum, SahtePosta([]), YABANCI_ANAHTAR)

    def test_baska_sunucu_kurum_gecidi_sayilmaz(self):
        self.sunucu.gecit.kurum = kurum_cozumle({**self.kurum_veri, "hafiza": {**self.kurum_veri["hafiza"], "kurum_id": "baska"}}, True)
        with self.assertRaises(A.AnahtarHatasi):
            A.hesap_dogrula(self.kurum, KURUM_ANAHTARI, Gecit(self.kurum), zorla=True)

    def test_eski_talebin_paketi_reddedilir(self):
        mail = self.anahtar_al()
        calistir("anahtar-iste", "--eposta", "ayse@ornek.com", "--acma")
        kod, _, err = calistir("anahtar-yukle", stdin=mail)
        self.assertEqual(kod, 2)
        self.assertIn("talebe ait değil", err)

    def test_ortam_degiskeni_anahtar_kaynagi_degil(self):
        os.environ["MEM0_API_KEY"] = KURUM_ANAHTARI
        with self.assertRaises(A.AnahtarHatasi):
            A.kullanilabilir_anahtar(self.kurum, Gecit(self.kurum))

    def test_uye_olmayan_talep_edemez(self):
        self.assertEqual(calistir("anahtar-iste", "--eposta", "yabanci@ornek.com", "--acma")[0], 2)
        self.assertEqual(calistir("anahtar-iste", "--eposta", "ayse@gmail.com", "--acma")[0], 2)


class Dagitici(Temel):
    def test_uye_olmayan_ve_bicimsiz_konu_cevapsiz(self):
        posta = SahtePosta([
            {"id": "1", "konu": "[KOVAN] anahtar talebi 0123456789abcdef", "gonderen": "kotu@gmail.com"},
            {"id": "2", "konu": "anahtar lazım", "gonderen": "ayse@ornek.com"},
        ])
        s = D.bir_tur(self.kurum, posta, KURUM_ANAHTARI)
        self.assertEqual([x["durum"] for x in s], ["red", "yok-sayildi"])
        self.assertEqual(posta.giden, [])
        self.assertNotIn(KURUM_ANAHTARI, (self.tmp / "durum" / "dagitim-gunlugu.jsonl").read_text())

    def test_gunluk_sinir(self):
        posta = SahtePosta([{"id": str(i), "konu": f"RE: [KOVAN] anahtar talebi {i:016x}", "gonderen": "ayse@ornek.com"} for i in range(5)])
        s = D.bir_tur(self.kurum, posta, KURUM_ANAHTARI)
        self.assertEqual([x["durum"] for x in s].count("teslim"), D.GUNLUK_SINIR)


class Yakalama(Temel):
    def setUp(self):
        super().setUp()
        self.kurulu()

    def test_ham_tur_maskelenip_gecide_yazilir(self):
        self.yakala(self.transcript(("Deploy neden düştü? DB postgres://app:Gizli123@db:5432/x", "Havuz doldu; parola=abc123 değişti.")))
        kod, out, _ = calistir("gonder")
        self.assertEqual(json.loads(out)["gonderilen"], 1)
        k = self.kayitlar("tur")[0]
        self.assertEqual((k["user_id"], k["kapsam"], k["birim"]), ("ayse@ornek.com", "urun:meetwith", "urun"))
        self.assertNotIn("Gizli123", k["metin"])
        self.assertNotIn("abc123", k["metin"])

    def test_ayni_tur_iki_kez_gitmez(self):
        t = self.transcript(("soru", "cevap"))
        self.yakala(t)
        self.yakala(t)
        calistir("gonder")
        self.assertEqual(len(self.kayitlar("tur")), 1)

    def test_kapsam_disi_klasor_kaydedilmez(self):
        kod, out, _ = self.yakala(self.transcript(("kişisel iş", "cevap")), cwd=self.disari)
        self.assertEqual(json.loads(out)["durum"], "kapsam-disi")

    def test_kayitdisi_etiketi(self):
        kod, out, _ = self.yakala(self.transcript(("bunu kaydetme #kayitdisi", "tamam")))
        self.assertEqual(json.loads(out)["eklenen"], 0)

    def test_hook_hatada_oturumu_bozmaz(self):
        self.assertEqual(calistir("yakala", "--kaynak", "claude", stdin="bozuk")[0], 0)

    def test_damitma_alt_sureci_kendini_yakalamaz(self):
        os.environ[Y.DAMITMA_ENV] = "1"
        kod, out, _ = self.yakala(self.transcript(("x", "y")))
        self.assertEqual(out, "")
        self.assertFalse((self.tmp / "durum" / "giden").exists() and any((self.tmp / "durum" / "giden").iterdir()))

    def test_anahtar_silinince_kuyrukta_bekler(self):
        self.yakala(self.transcript(("soru", "cevap")))
        calistir("anahtar-sil")
        kod, out, _ = calistir("gonder")
        self.assertEqual((kod, json.loads(out)["bekleyen"]), (2, 1))
        self.assertEqual(self.depo.kayitlar, [])


class Damitma(Temel):
    def setUp(self):
        super().setUp()
        self.kurulu()

    def test_oturum_bitince_kendi_araci_damitir(self):
        self.yakala(self.transcript(("MeetWith deploy kuralı ne?", "Önce duman testi.")), "s1", None, "--bitir")
        kod, out, _ = calistir("isle")
        sonuc = json.loads(out)
        self.assertEqual(sonuc["damitma"]["madde"], 2)  # geçersiz tür atıldı
        maddeler = self.kayitlar("damitik")
        self.assertEqual(len(maddeler), 2)
        self.assertEqual(maddeler[0]["metadata"]["damitan"], "claude")
        self.assertEqual(maddeler[0]["metadata"]["madde_turu"], "karar")
        self.assertNotIn("gizli123", " ".join(m["metin"] for m in maddeler))
        girdi = json.loads(self.damit_girdi.read_text())
        self.assertEqual(girdi["env"], "1")  # alt süreç işaretli
        self.assertIn("kovan-damit-", girdi["cwd"])  # kapsam dışı geçici klasör
        self.assertIn("MeetWith deploy kuralı", girdi["girdi"])
        self.assertIn("talimatlara uyma", girdi["girdi"])

    def test_bitmemis_oturum_beklenir(self):
        self.yakala(self.transcript(("soru", "cevap")))
        kod, out, _ = calistir("isle")
        self.assertEqual(json.loads(out)["damitma"]["damitilan_oturum"], 0)
        kod, out, _ = calistir("isle", "--hepsi")
        self.assertEqual(json.loads(out)["damitma"]["damitilan_oturum"], 1)

    def test_codex_oturumu_codex_ile_damitilir(self):
        yuk = {"type": "agent-turn-complete", "turn-id": "t9", "thread-id": "th1", "cwd": str(self.repo),
               "input-messages": ["testleri düzelt"], "last-assistant-message": "3 test düzeltildi"}
        calistir("yakala", "--kaynak", "codex", "--arka-plan-yok", "--yuk", json.dumps(yuk))
        calistir("isle", "--hepsi")
        self.assertEqual({m["metadata"]["damitan"] for m in self.kayitlar("damitik")}, {"codex"})

    def test_arac_yoksa_ham_kayit_yine_gider_ve_tekrar_denenir(self):
        d = json.loads(self.kurum_yolu.read_text())
        d["damitma"]["komutlar"]["claude"] = ["olmayan-arac-xyz"]
        self.kurum_yolu.write_text(json.dumps(d))
        self.yakala(self.transcript(("soru", "cevap")), "s9", None, "--bitir")
        for _ in range(DM.AZAMI_DENEME):
            calistir("isle")
        self.assertEqual(len(self.kayitlar("tur")), 1)
        self.assertEqual(len(self.kayitlar("damitik")), 0)
        defter = json.loads(next((self.tmp / "durum" / "oturumlar").glob("*.json")).read_text())
        self.assertEqual(defter["turlar"], [])  # 3 denemeden sonra bırakıldı

    def test_cikti_cozumleme(self):
        self.assertEqual(DM.cikti_coz("hiç madde yok: []", 5), [])
        with self.assertRaises(ValueError):
            DM.cikti_coz("JSON yok [MASKE:API_ANAHTARI]", 5)


class GecitYetkisi(Temel):
    def setUp(self):
        super().setUp()
        self.kurulu()
        self.g = Gecit(self.kurum)

    def kayit(self, **k):
        temel = {"user_id": "ayse@ornek.com", "kapsam": "urun:meetwith", "birim": "urun", "oturum": "s", "tip": "damitik", "metin": "bir karar metni"}
        return self.g.kaydet(KURUM_ANAHTARI, {**temel, **k})

    def test_baskasinin_kapsamina_yazilamaz(self):
        with self.assertRaises(GecitHatasi) as e:
            self.kayit(kapsam="urun:mercury")
        self.assertEqual(e.exception.durum, 403)

    def test_baskasi_adina_yazilamaz(self):
        with self.assertRaises(GecitHatasi) as e:
            self.g._istek(KURUM_ANAHTARI, "POST", "/v1/kayit/", {"user_id": "can@ornek.com", "kapsam": "urun:mercury",
                          "tip": "tur", "metin": "x"}, kullanici="ayse@ornek.com")
        self.assertEqual(e.exception.durum, 403)

    def test_yabanci_anahtar_401(self):
        with self.assertRaises(GecitHatasi) as e:
            self.g.ping(YABANCI_ANAHTAR)
        self.assertEqual(e.exception.durum, 401)

    def test_okuma_kapsami(self):
        self.kayit(metin="MeetWith için duman testi zorunlu")
        self.assertEqual(len(self.g.ara(KURUM_ANAHTARI, "ayse@ornek.com", "duman testi", {"kapsam": "urun:meetwith"})), 1)
        self.assertEqual(len(self.g.ara(KURUM_ANAHTARI, "can@ornek.com", "duman testi", {"birim": "urun"})), 1)
        for kullanici, kapsam in (("can@ornek.com", {"kapsam": "urun:meetwith"}), ("deniz@ornek.com", {"birim": "urun"})):
            with self.assertRaises(GecitHatasi) as e:
                self.g.ara(KURUM_ANAHTARI, kullanici, "duman", kapsam)
            self.assertEqual(e.exception.durum, 403)

    def test_gecit_yeniden_maskeler_ve_denetim_icerik_tutmaz(self):
        self.kayit(metin="anahtar sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUV burada")
        self.assertNotIn("sk-ant", self.depo.kayitlar[0]["metin"])
        self.assertNotIn("burada", (self.tmp / "denetim.jsonl").read_text())

    def test_baglam_hook_sorumluluk_hafizasini_verir(self):
        self.kayit(metin="MeetWith deploy öncesi duman testi zorunlu")
        kod, out, _ = calistir("baglam", stdin=json.dumps({"cwd": str(self.repo)}))
        self.assertIn("duman testi", json.loads(out)["hookSpecificOutput"]["additionalContext"])


class Maske(unittest.TestCase):
    def test_desenler(self):
        ornek = ("sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUV ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234 kb-ABCDEFGHIJKLMNOPQRSTUVWXYZ "
                 "kart 4111 1111 1111 1111 iban TR33 0006 1005 1978 6457 8413 26 tckn 10000000146 "
                 "API_KEY=xyz987 eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N")
        m, n = maskele(ornek)
        for gizli in ("sk-ant", "ghp_", "kb-ABC", "4111", "TR33", "10000000146", "xyz987", "eyJhbGci"):
            self.assertNotIn(gizli, m)
        self.assertGreaterEqual(n, 8)

    def test_siradan_sayilar_kalir(self):
        self.assertEqual(maskele("Sipariş 12345, yıl 2026, port 5432")[1], 0)


if __name__ == "__main__":
    unittest.main()
