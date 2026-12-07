# Kovan

Kurumun yapay zekâ kodlama ve sohbet oturumlarını tek bir ortak hafızada toplayan istemci ve hafıza geçidi.

Ekipte herkes kendi aboneliğiyle Claude Code, Codex, Gemini CLI ya da Antigravity kullanır. Kovan bu oturumları, yalnızca kişinin kendi sorumluluk kapsamına giren kısmıyla, kurumun tek hafıza deposuna yazar. Bir sonraki oturumda aynı birimden herkes bu hafızadan bağlam alır.

![Kovan mimarisi](docs/mimari.svg)

## Neden

- **Tek hafıza, tek anahtar.** Bireysel API anahtarı yoktur. Kişi kendi hafıza hesabını açıp sisteme bağlayamaz. Hafızaya erişen tek anahtar kurumun anahtarıdır ve yalnız kurumun belirlediği e-posta adresinden, talebe karşılık dağıtılır.
- **Kapsam kişinin sorumluluğudur.** Kurum dosyası her kişiye birim ve sorumluluk (git deposu, klasör) tanımlar. Sorumluluk dışındaki oturum yakalanmaz.
- **Damıtma kişinin kendi aracıyla.** Oturum özetini kişinin zaten kullandığı CLI (claude, codex, gemini, agy) kendi aboneliğiyle çıkarır. Kuruma ek LLM anahtarı gerekmez.
- **Gömme kurumun sunucusunda.** Vektörleştirme hafıza geçidinin arkasındaki yerel embedding modeliyle yapılır. Dışarıya veri ya da anahtar gitmez.

## Bileşenler

| Bileşen | Nerede çalışır | Görevi |
|---|---|---|
| `kovan` istemcisi | Kişinin bilgisayarı | Hook ile oturumu yakalar, maskeler, damıtır, geçide gönderir; oturum başında bağlam getirir |
| Kurum dosyası `kurum.json` | Kişinin bilgisayarı, root sahipli sistem yolu | Geçit adresi, anahtar parmak izi, üyeler, damıtma ayarları |
| Hafıza geçidi `kovan sunucu` | Kurum sunucusu | Anahtar ve üyelik kontrolü, kapsam kuralları, denetim günlüğü |
| mem0 açık kaynak + embedding modeli | Kurum sunucusu | Hafızanın saklanması ve anlamsal arama |
| Anahtar dağıtıcısı `kovan dagitici` | Kurum (zamanlanmış) | Belirlenen posta kutusundaki talepleri okuyup teslim paketini gönderir |

Ayrıntılı anlatım: [docs/MIMARI.md](docs/MIMARI.md)

## Gereksinimler

- Python 3.10 veya üstü. İstemci yalnız standart kütüphaneyi kullanır.
- Sunucu için: `mem0ai`, bir vektör deposu (pgvector ya da Qdrant) ve `sentence-transformers` ile yerel embedding modeli (örnek: `BAAI/bge-m3`).
- Damıtma için kişinin bilgisayarında desteklenen CLI'lardan en az biri.

## Hızlı başlangıç

### Yönetici

```bash
python3 kovan.py anahtar-uret --sakla        # kb-... kurum anahtarı üretir, anahtar zincirine koyar
python3 kovan.py parmak-izi < anahtar.txt    # kurum.json içindeki anahtar_sha256 için
```

`ornek/kurum.json` dosyasını kurumunuza göre doldurun ve MDM ile kişilerin bilgisayarına root sahipliğinde dağıtın:

- macOS: `/Library/Application Support/Kovan/kurum.json`
- Linux: `/etc/kovan/kurum.json`
- Windows: `%ProgramData%\Kovan\kurum.json`

İstemci kullanıcıya yazılabilir bir kurum dosyasını reddeder.

### Sunucu

```bash
pip install mem0ai sentence-transformers psycopg2-binary
python3 kovan.py sunucu --ayar /etc/kovan/sunucu.json
```

Örnek ayar: [ornek/sunucu.json](ornek/sunucu.json). Geçit HTTP dinler; önüne TLS sonlandıran bir ters vekil (nginx, Caddy) koyun. İstemci yalnız `https` adresini kabul eder.

### Kullanıcı

```bash
python3 kovan.py anahtar-iste --eposta ayse@ornek.com.tr   # talep maili açılır, gönderin
python3 kovan.py anahtar-yukle                              # teslim mailindeki paketi yapıştırın
python3 kovan.py kur                                        # Claude Code hook'ları + diğer araçlar için satırlar
python3 kovan.py doktor                                     # her şey yerinde mi
```

## Komutlar

| Komut | Kim | Ne yapar |
|---|---|---|
| `anahtar-iste` | kullanıcı | Kurum adresine talep maili hazırlar |
| `anahtar-yukle` | kullanıcı | Teslim paketini doğrular, anahtarı anahtar zincirine koyar |
| `anahtar-sil` | kullanıcı | Yerel anahtarı siler |
| `yakala` | hook | Oturum turlarını kuyruğa alır (`--kaynak claude/codex/gemini/antigravity/genel`) |
| `isle` | zamanlanmış | Biten ya da 30 dakika boşta kalan oturumları damıtır ve gönderir |
| `gonder` | zamanlanmış | Giden kutusunu geçide gönderir |
| `ara` | kullanıcı | Ortak hafızada arar (`--kapsam ben/sorumluluk/birim`) |
| `baglam` | hook | Oturum başında ilgili hafızayı getirir |
| `doktor` | kullanıcı | Kurulumu, anahtarı ve damıtıcıları denetler |
| `kur` | kullanıcı | Hook'ları kurar |
| `anahtar-uret`, `parmak-izi` | yönetici | Kurum anahtarı ve parmak izi |
| `dagitici-anahtar`, `dagitici` | yönetici | Posta tabanlı anahtar dağıtımı |
| `sunucu` | sunucu | Hafıza geçidi |

## Test

```bash
python3 -W error::ResourceWarning -m unittest tests/test_kovan.py
```

Testler gerçek bir geçidi bellek içi depoyla ayağa kaldırır, sahte bir damıtıcı betiğiyle uçtan uca akışı dener.

## Durum

Sürüm 0.2.0, deneme aşamasında.

- Damıtma `claude` (haiku) ve `agy` ile gerçek oturumlarda denendi.
- `codex exec` ile damıtma canlı denenmedi.
- Gemini CLI'nın bireysel Code Assist hesapları artık desteklenmiyor; kurumsal hesap ya da Antigravity gerekir.
- mem0 açık kaynak deposu (`Mem0OSSDepo`) gerçek `mem0ai` kurulumuyla henüz çalıştırılmadı; testler bellek içi depoyla koşuyor.

## Esin

Oturum yakalama ve hook yaklaşımı [avenoxai/avenoxbeyin](https://github.com/avenoxai/avenoxbeyin) projesinden esinlenmiştir (MIT).

## Lisans

MIT. Ayrıntı: [LICENSE](LICENSE)
