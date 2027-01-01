# Platform Abonelikleri

Türkiye'deki dijital aboneliklerin (Netflix, Spotify, ChatGPT, iCloud+ ve diğerleri) **güncel TL fiyatlarını, fiyat geçmişini ve zamlarını** gösteren web uygulaması. Şu an **79 servis ve 254 paket** var. Fiyatlar yalnızca servislerin resmi sayfalarından okunur ve onaylanmadan yayınlanmaz.

**Siteyi gezin / Live demo:** https://berkem7.github.io/platform-abonelikleri/ (gezilebilir kopya: fiyatlar hazırlandığı güne aittir, formlar kapalıdır)

> **In English:** A web app that tracks official Turkish prices of digital subscriptions: **254 plans from 79 services**. It reads the official pages twice a day, detects price changes, keeps a full price history, and publishes nothing without review. Built with Python, FastAPI, SQLAlchemy and MySQL.

![Ana sayfa](docs/ana-sayfa.png)

| Kategori sayfası (koyu tema) | Servis sayfası |
|---|---|
| ![Yapay zekâ paketleri](docs/kategori.png) | ![Netflix fiyatları](docs/servis.png) |

| Karşılaştırma | Aboneliklerim |
|---|---|
| ![Netflix, Disney+ ve HBO Max yan yana](docs/karsilastir.png) | ![Seçilen paketlerin toplamı](docs/aboneliklerim.png) |

![Son zamlar](docs/zamlar.png)

## Neler yapıyor?

- **Fiyat takibi:** 79 servisin paket fiyatları her gün 11:00 ve 20:00'de resmi kaynaklarından okunur. Farklı bir fiyat iki ayrı kontrolde aynı çıkarsa onaya düşer. Her kontrolden sonra yöneticiye tek özet e-posta gider: kaç paket okundu, hangisine zam geldi.
- **Fiyat geçmişi:** Eski fiyatlar resmi sayfaların Internet Archive kopyalarından bulunur, grafikte gösterilir.
- **Haber uyarısı:** 17 haber kaynağının başlıkları saatte bir taranır. Haberdeki fiyat kullanılmaz; sadece resmi sayfanın hemen kontrol edilmesini sağlar.
- **Zam alarmı:** Ziyaretçi hesap açmadan e-postayla alarm kurar, tek tıkla kapatır veya verisini siler.
- **Aboneliklerim:** Ziyaretçi kendi paketlerini seçer, aylık ve yıllık toplamını görür. Liste sadece kendi tarayıcısında durur. Listede olmayan aboneliği formla bildirebilir.
- **Karşılaştırma ve arama:** En fazla üç servis yan yana, yıllık maliyetiyle birlikte.
- **Bize ulaşın:** Ziyaretçi konusunu listeden seçip yazar, mesaj yöneticiye e-posta ile gider. Fiyatla ilgiliyse servisin resmi sayfası hemen kontrol edilir.
- **Yönetim paneli:** Onay, elle fiyat girişi, geçmiş fiyat, kaynak sağlığı, kullanıcı bildirimleri.
- Açık ve koyu tema, telefonda da çalışan tasarım.

## Nasıl çalışıyor?

```mermaid
flowchart LR
    A[Resmi sayfalar] --> B[Fiyat okuyucular]
    N[Haber başlıkları] -. ekstra kontrol .-> B
    B --> C{Fiyat değişti mi?}
    C -- hayır --> D[Kontrol kaydı]
    C -- evet --> E[Onay bekler + e-posta]
    E --> F[Yönetici onayı]
    F --> G[(MySQL fiyat geçmişi)]
    G --> H[Web sitesi]
    G --> I[Zam alarmı e-postaları]
```

İki ayrı süreç vardır: web sunucusu (FastAPI) ve zamanlanmış işleri yapan işçi (APScheduler).

## Öne çıkan teknik kararlar

- **Fiyat asla tahmin edilmez.** Sayfa yapısı beklenenden farklıysa kontrol "başarısız" olur, yayındaki fiyat değişmez. Doğrulanmamış fiyat yerine "—" yazar.
- **Fiyatın üzerine yazılmaz.** Her değişiklik yeni satırdır; son zam ve yıllık artış geçmişten hesaplanır. Para `DECIMAL`, `float` yok.
- **Belirsizlik gizlenmez.** Değişimin tam günü doğrulanamadıysa sitede sadece ay ("Nisan 2026") yazar.
- **Sitelere saygı.** `robots.txt`'ye uyulur, her sayfa kontrol başına bir kez istenir, engeller aşılmaya çalışılmaz.
- **Şüpheli değişim ayrıca işaretlenir.** Düşüş veya %60'tan büyük artış "şüpheli" sayılır; elle yazılan olağandışı tutar ikinci onay ister.
- **Güvenlik:** argon2 + TOTP ile iki adımlı giriş, CSRF koruması, hız sınırı, sıkı Content-Security-Policy, yüklenen görüntülerde EXIF temizliği, loglarda maskelenmiş e-posta.
- **KVKK:** Tek kişisel veri alarm e-postasıdır (isteğe bağlı bildirim görüntüsü hariç); bağlantı kodları veritabanında hash'li durur, yazı tipleri dahil hiçbir dosya üçüncü taraftan yüklenmez.

## Teknolojiler

Python 3.12 · FastAPI · Jinja2 · SQLAlchemy 2 · Alembic · MySQL · APScheduler · httpx · selectolax · Playwright · Pydantic 2 · Chart.js · pytest · sade CSS ve JavaScript

## Kurulum

MySQL'de boş bir `abonelik` ve bir `abonelik_test` veritabanı ile ikisine yetkili bir kullanıcı gerekir (karakter seti `utf8mb4`, sıralama `utf8mb4_turkish_ci`).

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env                       # veritabanı bilgilerini ve TOTP anahtarını doldurun
.venv/bin/alembic upgrade head
.venv/bin/python -m scripts.seed           # kategoriler, servisler, paketler
.venv/bin/python -m scripts.create_admin   # yönetici hesabı ve iki adımlı doğrulama
.venv/bin/uvicorn app.main:app             # http://localhost:8000
.venv/bin/python -m app.worker             # zamanlanmış işler (ayrı terminalde)
```

E-posta varsayılan olarak gönderilmez, terminale yazılır.

## Yedek

İşçi süreci veritabanını her gün `yedekler/` klasörüne yedekler (git'e girmez) ve 30 günden eskileri siler. `mysqldump` PATH'te değilse `.env` içindeki `MYSQL_BIN_DIR` doldurulur.

```bash
.venv/bin/python -m scripts.backup al                       # şimdi yedekle
.venv/bin/python -m scripts.backup liste
.venv/bin/python -m scripts.backup geri-yukle DOSYA         # onay ister, önce şu anki hâli de yedekler
```

`.env` yedeğe girmez, ayrıca saklanmalıdır.

## Testler

```bash
.venv/bin/python -m pytest
```

Her okuyucu, gerçek sayfadan kaydedilmiş bir örnekle denenir; testler internete çıkmaz. Kaydedilmiş sayfalar ilgili şirketlere ait olduğu için GitHub deposuna konmaz, orada bu örneklere dayanan testler atlanır.

## Yayınlama

Site şu an yayında değildir. Gereken dosyalar hazırdır (`Dockerfile`, `railway.json`, `scripts/serve.py`); adımlar [YAYIN.md](YAYIN.md) içindedir.

## Klasörler

| Klasör | İçerik |
|---|---|
| `app/fetchers` | Her servis için bir fiyat okuyucu |
| `app/services` | Fiyat hesapları, onay akışı, alarm, haber taraması |
| `app/scheduler` | Zamanlanmış işler |
| `app/routers`, `app/templates` | Sayfalar ve yönetim paneli |
| `alembic` | Veritabanı değişiklikleri |
| `scripts` | Kurulum, yayın başlatıcısı, elle kontrol ve arşivden eski fiyat toplama |

## Sınırlar

- Kişisel bir projedir, internette yayında değildir ve adı geçen şirketlerle bağlantısı yoktur. Logolar ve markalar sahiplerine aittir.
- Hepsiburada sayfasını programlara kapatıyor; fiyatı resmi sayfanın Internet Archive kopyasından okunur ve birkaç gün geriden gelebilir.
- Fiyatlar bilgi amaçlıdır. Ödeme yapmadan önce resmi siteye bakılmalıdır.
