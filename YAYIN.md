# Siteyi internette yayınlama

Bu dosya, yayın kararı verildiğinde sırayla yapılacakları anlatır. Şu an site **yayında değil**; aşağıdaki adımlar yapılmadan da yayınlanmaz.

Hazır olanlar: `Dockerfile` (sunucunun kurulumu), `railway.json` (Railway ayarları), `scripts/serve.py` (veritabanını günceller, siteyi ve işçi sürecini başlatır, çökeni yeniden açar), `scripts/preflight.py` (son kontrol), `requirements.lock` (paketlerin değiştirilemez sürümleri).

**Henüz denenmeyen:** Bu Mac'te Docker kurulu olmadığı için `Dockerfile` burada çalıştırılmadı. İlk kurulumu Railway yapacak; hata verirse yazdığı mesaja göre düzeltilir. Başlatıcı ve yayın ayarları Mac'te ayrı bir kopyada denendi.

## Gerekenler

| Ne | Neden | Ücret (25 Aralık 2026, kendi sayfalarından) |
|---|---|---|
| Alan adı | Sitenin adresi ve ziyaretçiye e-posta için şart | satıcıya göre değişir |
| Railway hesabı (Hobby) | Site, işçi süreci ve MySQL burada çalışır | ayda 5 $; içinde 5 $'lık kullanım var, aşarsa fark ödenir ([fiyatlar](https://railway.com/pricing)) |
| Resend hesabı | E-posta (Railway'in Hobby planı Gmail'in kullandığı SMTP bağlantısına [izin vermiyor](https://docs.railway.com/networking/outbound-networking)) | ücretsiz planda günde 100, ayda 3.000 e-posta ([fiyatlar](https://resend.com/pricing)) |
| GitHub hesabı | Kod Railway'e buradan gider; depo gizli (private) olabilir | ücretsiz |
| Hukukçu görüşü | `/gizlilik` metni taslaktır (KVKK) | — |

Şifreleri ve anahtarları **sadece sen** girersin; koda, git'e veya sohbete yazılmaz.

## 1. Veritabanı

1. Railway'de yeni proje aç, **MySQL** ekle. Proje bölgesi olarak Avrupa'yı seç.
2. MySQL servisinin **Settings → Networking** bölümünden geçici olarak **Public Access** (dış bağlantı) aç. Sana bir adres ve port verir.
3. Mac'te Terminal'e bunu yaz (`ADRES` ve `PORT` yerine verilenler). Sorduğu şifre, MySQL servisinin **Variables** bölümündeki `MYSQLPASSWORD`:

```bash
/usr/local/mysql/bin/mysql --ssl-mode=REQUIRED -h ADRES -P PORT -u root -p
```

4. Açılan ekrana bunları yapıştır. `UZUN_YENI_SIFRE` yerine en az 24 karakterlik yeni bir şifre yaz ve sakla:

```sql
CREATE DATABASE abonelik CHARACTER SET utf8mb4 COLLATE utf8mb4_turkish_ci;
CREATE USER 'abonelik_app'@'%' IDENTIFIED BY 'UZUN_YENI_SIFRE';
GRANT ALL PRIVILEGES ON abonelik.* TO 'abonelik_app'@'%';
exit
```

5. Mac'teki verinin güncel yedeğini al:

```bash
.venv/bin/python -m scripts.backup al
```

6. Yedeği Railway'e yükle (dosya adını bugünkü yedeğe göre değiştir; bu kez `abonelik_app` şifresini sorar):

```bash
gunzip -c yedekler/abonelik-2026-12-25.sql.gz | /usr/local/mysql/bin/mysql --ssl-mode=REQUIRED -h ADRES -P PORT -u abonelik_app -p abonelik
```

7. Dış bağlantıyı (Public Access) **kapat**. Site veritabanına Railway'in iç ağından bağlanır.

## 2. Site

1. Kodu gizli bir GitHub deposuna yükle, Railway projesine **GitHub Repo** olarak ekle.
2. Servise bir **Volume** ekle, bağlama yeri: `/data`. Kanıt kopyaları ve yedekler burada kalır. Hobby planında 5 GB'tır; günde en çok yaklaşık 46 MB eklenir (şimdiye kadarki en yoğun gün). Yer azalınca kontrol özeti e-postasında uyarı yazar.
3. Servisin tek kopya (1 replica) çalışması gerekir; diski sadece bir kopya kullanabilir.
4. **Variables** bölümüne şunları gir:

| Ad | Değer |
|---|---|
| `SITE_URL` | `https://alanadin.com` |
| `ALLOWED_HOSTS` | `healthcheck.railway.app` (Railway'in sağlık kontrolü bu adla gelir) |
| `CLIENT_IP_HEADER` | `X-Real-IP` |
| `DB_HOST` | `${{MySQL.MYSQLHOST}}` |
| `DB_PORT` | `${{MySQL.MYSQLPORT}}` |
| `DB_NAME` / `DB_USER` | `abonelik` / `abonelik_app` |
| `DB_PASSWORD` | 1. bölümde seçtiğin şifre |
| `TOTP_ENCRYPTION_KEY` | Mac'teki `.env` dosyasındakiyle **aynı** (yoksa iki adımlı giriş çalışmaz) |
| `CONTACT_EMAIL` | Fiyat sayfalarına giden isteklerde görünen iletişim adresi |
| `EMAIL_BACKEND` | `resend` |
| `RESEND_API_KEY` | Resend'den aldığın anahtar |
| `EMAIL_FROM` | `Platform Abonelikleri <bilgi@alanadin.com>` (alan adı Resend'de doğrulanmış olmalı) |
| `ADMIN_NOTIFY_EMAIL` | Özet e-postaların geleceği adres |
| `CHECK_TIMES` / `FX_TIME` | `11:00,20:00` / `10:00` |

`APP_ENV`, `DATA_DIR`, `HOST` ve tarayıcı ayarları `Dockerfile` içinde hazırdır, `PORT`'u Railway verir. Eksik veya tehlikeli bir ayar varsa site hiç açılmaz ve günlükte (Logs) sebebini Türkçe yazar.

5. **Settings → Networking → Custom Domain** ile alan adını bağla. HTTPS sertifikasını Railway kendisi alır.
6. `/yonetim` adresine her zamanki şifren ve kodunla gir.

## 3. Yayından hemen sonra

1. Mac'teki siteyi ve işçi sürecini durdur; yoksa resmi sayfalara iki kat istek gider ve özet e-posta iki kez gelir:

```bash
bin/site durdur
```

2. Son kontrolü çalıştır (sadece bakar, bir şey değiştirmez):

```bash
.venv/bin/python -m scripts.preflight https://alanadin.com
```

3. İlk 11:00 veya 20:00 kontrolünden sonra özet e-postaya bak. Bazı siteler sunucu adreslerini engelleyebilir; Mac'te okunan bir sayfa orada okunamazsa e-postada adı yazar.
4. İlk yedeğin `/data/yedekler` içinde oluştuğuna bak ve ara sıra başka bir yere indir. Yedek siteyle aynı yerde durursa ikisi birden kaybolabilir.

## Büyük saldırılar (DDoS)

Sitenin kendi korumaları tek bilgisayardan veya küçük gruplardan gelen saldırıyı karşılar. Binlerce bilgisayardan gelen saldırı sunucuya ulaşmadan durdurulmalıdır: alan adını Cloudflare'e bağlayıp (ücretsiz planı var) siteyi onun arkasına almak gerekir. O zaman `CLIENT_IP_HEADER=CF-Connecting-IP` olur ve Railway'in kendi verdiği adres (`….up.railway.app`) kapatılır; açık kalırsa saldırgan Cloudflare'i atlayıp bu başlığı uydurabilir.

Hiçbir site için "asla hacklenmez, asla çökmez" denemez. Ayda bir güncelleme ve tarama yapılmalıdır:

```bash
.venv/bin/python -m scripts.lock_requirements
```

(önce paketler güncellenir ve testler çalıştırılır)

## Geri dönmek

- Yeni sürüm bozuksa: Railway'de **Deployments** listesinden önceki sürüm seçilip **Rollback** yapılır.
- Veri bozulduysa: 1. bölümdeki yükleme adımı son sağlam yedekle tekrarlanır.
- Tamamen Mac'e dönmek için Railway'deki servis durdurulur, son yedek Mac'e yüklenir, `bin/site baslat` çalıştırılır.
