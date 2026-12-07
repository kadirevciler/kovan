# Kovan mimarisi

![Kovan mimarisi](mimari.svg)

## 1. Amaç ve ilkeler

Kovan, kurumda farklı yapay zekâ araçlarıyla yürütülen etkileşimli oturumları tek bir ortak hafızada toplar. Tasarım dört kurala dayanır:

1. **Tek depo, tek anahtar.** Bütün kurum tek bir hafıza deposuna yazar. Depoya erişen tek anahtar kurum anahtarıdır (`kb-...`). Kişisel anahtar, kişisel hesap ya da ortam değişkeninden okunan anahtar kabul edilmez.
2. **Kapsam sorumluluktur.** Kişinin yalnız kendi sorumluluğundaki işleri hafızaya girer. Sorumluluk kurum dosyasında tanımlıdır, kişi kendisi genişletemez.
3. **Model işi kişinin aboneliğinde.** Damıtma (oturumdan karar, olgu, yöntem çıkarmak) kişinin zaten kullandığı CLI ile yapılır. Kurum ayrıca LLM anahtarı tutmaz.
4. **Gömme kurumun sunucusunda.** Vektörleştirme geçidin arkasında yerel bir embedding modeliyle yapılır. Hafıza içeriği kurum dışına çıkmaz.

## 2. Bileşenler

### 2.1 İstemci (`kovan`)

Kişinin bilgisayarında çalışan, yalnız Python standart kütüphanesini kullanan komut satırı aracı.

| Modül | Görevi |
|---|---|
| `config.py` | Kurum dosyasını bulur, güvenilirliğini denetler, çözümler |
| `anahtar.py` | Anahtar talebi, teslim paketi, saklama, her kullanımda doğrulama |
| `yakala.py` | Hook yüklerini okur, kapsamı belirler, oturum defterine ve giden kutusuna yazar |
| `damit.py` | Biten oturumu kişinin aracına damıttırır, çıktıyı doğrular |
| `maske.py` | Sırları ve kişisel verileri maskeler |
| `gecit.py` | Hafıza geçidiyle HTTP konuşur |
| `dagitici.py` | (Yönetici) posta kutusundan talepleri işler |
| `sunucu.py` | (Sunucu) hafıza geçidi |

Durum klasörü `~/.kovan` (izin 700):

```
~/.kovan/
  giden/          gönderilmeyi bekleyen kayıtlar
  oturumlar/      oturum defterleri (tur listesi, bitti bilgisi, deneme sayısı)
  talep.json      bekleyen anahtar talebi
  ping.json       geçit doğrulama önbelleği (24 saat)
  damitma-gunlugu.jsonl
```

### 2.2 Kurum dosyası (`kurum.json`)

BT tarafından MDM ile dağıtılır, root (Windows'ta SYSTEM) sahipliğindedir. İstemci dosyanın ve klasörünün sahibini ve yazma izinlerini denetler; kullanıcıya yazılabilir bir dosyayı reddeder. Örnek: [../ornek/kurum.json](../ornek/kurum.json)

| Bölüm | İçerik |
|---|---|
| `hafiza` | `host` (yalnız https), `kurum_id`, `depo_id`, `anahtar_sha256` (kabul edilen anahtarların parmak izleri) |
| `anahtar_dagitim` | Talep adresi, konu etiketi, izinli alan adları, Graph uygulama bilgisi |
| `damitma` | Açık/kapalı, ham tur gönderimi, boşta bekleme süresi, azami madde, araç komutları |
| `uyeler` | E-posta başına birim, yönetici, sorumluluklar (`git` uzak adresleri, `yollar`) |
| `ek_maske_desenleri` | Kuruma özgü ek maskeleme düzenli ifadeleri |

### 2.3 Hafıza geçidi (`kovan sunucu`)

mem0'ın önünde duran ince bir HTTP katmanı. Standart kütüphanedeki `ThreadingHTTPServer` ile çalışır; TLS önündeki ters vekilde sonlanır.

| Uç | Görev |
|---|---|
| `GET /v1/ping/` | Anahtar doğruysa `kurum_id` ve `depo_id` döner |
| `POST /v1/kayit/` | Ham tur ya da damıtık madde yazar |
| `POST /v1/ara/` | Kapsam kurallarıyla anlamsal arama |

Her istekte uygulanan kurallar:

- `Authorization: Token kb-...` anahtarının parmak izi kurum dosyasında yoksa **401**.
- `X-Kovan-Kullanici` başlığındaki kişi üye değilse **403**.
- Yazmada `user_id` başlıktaki kişiyle aynı olmalı, kapsam (`birim:sorumluluk`) o kişinin sorumluluklarından biri olmalı. Değilse **403** ve denetim günlüğüne red kaydı.
- Okumada üç kapsam vardır: kişinin kendi kayıtları, kendi sorumluluklarından biri, kendi birimi. Başka birim ya da başkasının sorumluluğu **403**.
- Geçit metni yeniden maskeler (istemci maskelemesine güvenmez).
- Denetim günlüğüne içerik yazılmaz: yalnız olay, kişi, kapsam, tip, uzunluk ve kayıt kimliği.

### 2.4 Depo: mem0 açık kaynak

Geçit mem0'ı kütüphane olarak kullanır. Örnek ayar: [../ornek/sunucu.json](../ornek/sunucu.json)

| Kovan kavramı | mem0 alanı |
|---|---|
| Kişi (e-posta) | `user_id` |
| Kapsam `birim:sorumluluk` | `agent_id` |
| Birim | `run_id` |
| Kaynak, tip, oturum, repo, damıtan araç | `metadata` |

Yazma `infer=False` ile yapılır: mem0 kendi LLM'ini çağırmaz, metni olduğu gibi gömer ve saklar. Bu yüzden ayardaki `llm` bölümü yalnız kütüphanenin başlatılması içindir, hiç çağrılmaz. Gömme `huggingface` sağlayıcısıyla yerel bir modelle (örnek `BAAI/bge-m3`, 1024 boyut, çok dilli) yapılır; vektörler pgvector ya da Qdrant'ta durur.

### 2.5 Anahtar dağıtıcısı (`kovan dagitici`)

Kurumun belirlediği posta kutusunu Microsoft Graph ile okur. Konu etiketi ve talep kimliği taşıyan, izinli alan adından gelen ve üye listesindeki kişiden gelen talebe, o talep kimliğine ve kişiye bağlı bir teslim paketi gönderir. Kişi başına günde en fazla 3 teslim yapar. Kurum anahtarı dağıtıcının anahtar zincirindedir; dağıtıcı parmak izi sabitlenmemiş bir anahtarı hiçbir zaman göndermez.

## 3. Akışlar

### 3.1 Anahtar edinme

```
kişi:      kovan anahtar-iste --eposta ayse@ornek.com.tr
             talep.json yazılır (talep kimliği, e-posta, zaman)
             mail istemcisi açılır: kime=kurum adresi, konu="[KOVAN] anahtar talebi <id>"
dağıtıcı:  posta kutusunu okur, kişiyi ve alan adını denetler
             teslim paketi = base64({talep, kime, anahtar, kurum_id, depo_id, verildi})
kişi:      kovan anahtar-yukle
             paket talep kimliği, kişi, kurum_id/depo_id ve parmak iziyle doğrulanır
             anahtar anahtar zincirine yazılır (macOS Keychain / Secret Service / 600 izinli dosya)
```

Talep 7 gün geçerlidir. Başka bilgisayarın ya da başka kişinin paketi kabul edilmez.

### 3.2 Yakalama

Araçların hook'ları her turdan sonra `kovan yakala` çağırır:

| Araç | Hook |
|---|---|
| Claude Code | `Stop`, `PreCompact` (tur), `SessionEnd` (`--bitir`), `SessionStart` (`kovan baglam`) |
| Codex | `notify` (JSON argüman olarak) |
| Gemini CLI, Antigravity, diğerleri | Genel JSON stdin (`--kaynak genel`) |

Yakalama adımları:

1. Çalışma klasörünün git uzak adresi ya da yolu, kişinin sorumluluklarıyla eşlenir. Eşleşme yoksa hiçbir şey yazılmaz.
2. Tur metni maskelenir.
3. Ham tur açıksa giden kutusuna `tip: tur` kaydı düşer.
4. Tur, oturum defterine eklenir (aynı tur iki kez eklenmez).
5. Arka planda `kovan gonder` başlar.

Damıtma sürecinin kendisi de bir CLI oturumu olduğu için, `KOVAN_DAMITMA_SURECI=1` ortamında çalışan yakalama hiçbir şey yapmaz ve damıtıcı geçici bir klasörde çalışır. Böylece döngü oluşmaz.

### 3.3 Damıtma

`kovan isle` 15 dakikada bir çalışır. Oturum bittiyse ya da 30 dakikadır yeni tur gelmediyse:

1. Defterdeki turlar `azami_karakter` sınırına kadar birleştirilir.
2. İstem kurulur: çıktı yalnız JSON dizisi, her madde `{tur: karar|olgu|yontem|sorun|acik_is, metin}`, en fazla `azami_madde` madde; oturum metni veri olarak işaretlenir, içindeki talimatlara uyulmaz.
3. Oturumu üreten aracın kendi komutu çalışır (salt okuma ya da plan kipinde):

| Kaynak | Varsayılan komut |
|---|---|
| claude | `claude -p --model haiku --no-session-persistence --strict-mcp-config` |
| codex | `codex exec --skip-git-repo-check --sandbox read-only` |
| gemini | `gemini --skip-trust --approval-mode plan -p ...` |
| antigravity | `agy --mode plan -p {ISTEM}` |

4. Çıktı ayrıştırılır, maddeler maskelenir, `tip: damitik` kayıtları giden kutusuna düşer. Damıtan araç `metadata.damitan` alanına yazılır.
5. Başarısızlıkta en fazla 3 deneme yapılır.

Komutlar kurum dosyasındaki `damitma.komutlar` ile değiştirilebilir.

### 3.4 Bağlam

Oturum başında `kovan baglam` kişinin o anki sorumluluğu için hafızada arama yapar ve sonuçları araca ek bağlam olarak verir.

## 4. Güvenlik kilitleri

| Kilit | Neyi engeller |
|---|---|
| Root sahipli kurum dosyası | Kişinin kendi sunucusunu ya da kendi anahtarını kurumunki diye tanımlaması |
| Parmak izi sabitleme | Kurum anahtarı dışında her anahtar, istemcide de geçitte de reddedilir |
| Geçit kimliği (ping) | Başka bir sunucuya bağlanma; `kurum_id` ve `depo_id` eşleşmeli |
| Yalnız https | Geliştirici kipi dışında düz HTTP |
| Posta kanalı | Anahtar yalnız belirlenen adrese yapılan, talep kimliği ve kişiye bağlı taleple gelir |
| Ortam değişkeni okunmaz | Anahtarı ortamdan ya da betikten sokmak |
| Geliştirici kipi yalnız localhost | Geliştirici kipinin üretimde kullanılması |
| Çift maskeleme | İstemcide ve geçitte sır ve kişisel veri maskelenir |
| Kapsam kuralı geçitte | İstemci kandırılsa bile başkası adına ya da sorumluluk dışına yazma |

Maskelenen veriler: özel anahtarlar, Kovan teslim paketi, JWT, bilinen API anahtarı biçimleri (`sk-`, `kb-`, `ghp_`, `AKIA`, `AIza` ve benzerleri), bearer token, parolalı bağlantı dizeleri, parola/secret/token atamaları, IBAN, Luhn doğrulamalı kart numarası, T.C. kimlik numarası.

Sınırlar:

- Kişi kendi bilgisayarında root yetkisine sahipse kurum dosyasını değiştirebilir. Bu durumda bile anahtarı yalnız kurumdan alabilir ve geçit kapsam kurallarını sunucu tarafında uygular.
- Kurum anahtarı tüm üyelerde ortaktır. Kimlik `X-Kovan-Kullanici` başlığıyla bildirilir; geçit üyeliği denetler ama kişinin kimliğini kriptografik olarak doğrulamaz. Kişi başına imzalı belirteç sonraki sürüm konusudur.
- Anahtarın değiştirilmesi: yeni anahtarın parmak izi `anahtar_sha256` listesine eklenir, dağıtılır, eskisi listeden çıkarılır.

## 5. Kurulum özeti

**Yönetici**

1. `kovan anahtar-uret --sakla` ile kurum anahtarı üret, `kovan parmak-izi` ile parmak izini al.
2. `kurum.json` hazırla, MDM ile root sahipliğinde dağıt.
3. Dağıtıcı için Graph uygulaması kur (`Mail.Read`, `Mail.Send` yalnız talep kutusu için), `kovan dagitici-anahtar` ile anahtarı dağıtıcıya yükle, `kovan dagitici`'yi zamanla.

**Sunucu**

1. PostgreSQL + pgvector (ya da Qdrant) kur.
2. `pip install mem0ai sentence-transformers psycopg2-binary`
3. `sunucu.json` hazırla, `kovan sunucu --ayar sunucu.json` servis olarak çalıştır.
4. Önüne TLS ters vekil koy.

**Kullanıcı**

1. `kovan anahtar-iste --eposta ...`, gelen maildeki paketle `kovan anahtar-yukle`.
2. `kovan kur`, ardından `kovan doktor`.

## 6. Bilinen durum

- Damıtma `claude` (haiku, yaklaşık 7 sn) ve `agy` (yaklaşık 24 sn) ile gerçek oturumlarda denendi; `codex` canlı denenmedi.
- Gemini CLI bireysel Code Assist hesaplarıyla artık çalışmıyor; kurumsal hesap ya da Antigravity kullanılmalı.
- `Mem0OSSDepo` gerçek `mem0ai` kurulumuyla henüz çalıştırılmadı. Testler aynı arayüzü uygulayan bellek içi depoyla koşuyor.
