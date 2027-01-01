# Platform Abonelikleri — Gereksinimler

## 1. Proje özeti
Türkiye'deki dijital aboneliklerin (yapay zekâ, dizi-film, spor, müzik, oyun, bulut, verimlilik, e-ticaret, eğitim, sosyal) **güncel TL fiyatlarını**, **fiyat geçmişini** ve **zamlarını** gösteren bir bilgi sitesi.

- Haber sitesi DEĞİL: makale/yazı yayınlanmaz. Sadece veri gösterilir.
- Tüm fiyatlar **servislerin kendi resmi sayfalarından** gelir. Haber sitelerinden fiyat alınmaz.
- Hiçbir fiyat değişikliği **admin onayı olmadan** yayınlanmaz.
- Her fiyatın yanında **kaynak linki**, **son kontrol** ve **son değişim** tarihi görünür.

## 2. Kullanıcılar
- **Ziyaretçi:** Fiyatlara bakar, karşılaştırır, zam alarmı kurar. Hesap açmaz.
- **Admin (tek kişi):** Fiyat değişikliklerini onaylar, servis/paket yönetir, geçmiş fiyat ekler.

## 3. Herkese açık sayfalar
| Sayfa | Adres | İçerik |
|---|---|---|
| Ana sayfa | `/` | Solda kategoriler, üstte "en son zam alanlar" (3 kart), "Son kontrol: 2 Aralık" etiketi (saat yazmaz), servis kartları (en ucuz paket fiyatı, son değişim tarihi, 1 yıllık değişim %), sıralama: en popüler (varsayılan) / en son zam / en ucuz / 1 yılda en çok artan |
| Kategori | `/kategori/{slug}` | O kategorideki servisler, tablo görünümü, kanal filtresi (web / App Store / Google Play) |
| Servis detayı | `/{servis-slug}` | Tüm paketler (aylık + yıllık), her pakette önceki fiyat ve son zam oranı, "Son kontrol" ve "Son değişim" kutuları, paket bazlı fiyat geçmişi grafiği, varsa "Duyurulan zam" kutusu, kaynak linki, "Zam gelince haber ver" butonu, "Fiyat yanlış mı? Bildir" linki |
| Son zamlar | `/zamlar` | Tüm onaylı zamlar, en yeni üstte. Filtre: son 30 gün / 6 ay / 1 yıl / kategori |
| Karşılaştır | `/karsilastir?s=netflix,disney-plus` | En fazla 3 servis yan yana. Satırlar: en ucuz paket, en üst paket, en ucuz paketle 1 yıllık maliyet, yıllık ödeme seçeneği, son zam oranı. Her satırda en ucuz vurgulanır |
| Arama | Üst menüde | Servis adına göre anlık arama |
| Bize ulaşın | `/bize-ulasin` | Konu seçmeli mesaj formu; mesaj admin'e e-posta gider |
| Zam alarmı | Servis sayfasındaki buton + `/alarm` | E-posta ile alarm kurma, doğrulama ve iptal |
| Kaynaklar ve yöntem | `/yontem` | Fiyatların nereden, nasıl ve ne sıklıkla alındığı |
| Gizlilik / KVKK | `/gizlilik` | Aydınlatma metni, e-posta verisinin kullanımı, silme talebi |

## 4. Genel özellikler
- **Açık / koyu tema:** Üst menüde buton. İlk girişte cihaz ayarına göre açılır, seçim tarayıcıda hatırlanır. Renkler `app/static/css/site.css` dosyasının başında.
- **Fiyat gösterimi:** Türk formatı (`1.299,99 ₺`). Dolar fiyatlı servislerde (örneğin ChatGPT web) dolar fiyatı ve "TL karşılığı kura göre değişir" notu gösterilir. Kur, TCMB'den günlük alınır.
- **Kanal:** Aynı paketin web, App Store ve Google Play fiyatı farklıysa ayrı satırlar olarak gösterilir.
- **"—" gösterimi:** Doğrulanmış fiyat yoksa "—" ve "veri bekleniyor" yazar. Tahmini fiyat asla gösterilmez.
- **Mobil uyum:** Ana hedef web, ama sayfalar telefonda da düzgün görünmeli.
- **Logolar:** Marka logoları kullanılmaz, servis adının baş harfleri gösterilir.

## 5. Fiyat toplama sistemi

### 5.1 Katmanlar
1. **Resmi sayfa kontrolü (ana kaynak):** Her gün **11:00 ve 20:00** (Europe/Istanbul). Her servisin resmi Türkiye fiyat sayfası okunur.
2. **Erken uyarı:** Saatte bir, haber RSS beslemelerinde "{servis adı} zam" gibi başlıklar aranır. Eşleşme olursa o servisin resmi sayfası hemen ekstra kontrol edilir. Haberdeki fiyat ASLA kullanılmaz, sadece kontrolü tetikler.
3. **Kullanıcı bildirimi:** "Fiyat yanlış / zam geldi" formu (isteğe bağlı ekran görüntüsü). Admin'e iletilir ve ekstra kontrol tetiklenir.

### 5.2 Her kontrolün sonucu
- **Aynı fiyat:** Sadece `son_kontrol` güncellenir. "Son değişim" eski tarihinde kalır.
- **Farklı fiyat:** Yeni fiyat `onay_bekliyor` durumunda kaydedilir, sayfanın kanıt kopyası saklanır, admin'e e-posta gider. Yayındaki fiyat değişmez.
- **Okunamadı / şüpheli:** Yayındaki fiyat aynen kalır. Kontrol "başarısız" kaydedilir, admin'e uyarı gider.

### 5.3 Doğrulama kuralları (otomatik)
- Para birimi TRY değilse (dolar fiyatlı paketler hariç) reddedilir.
- Fiyat sıfır, negatif ya da sayı değilse reddedilir.
- Önceki fiyata göre **%60'tan fazla artış** veya **herhangi bir düşüş** "şüpheli" olarak işaretlenir.
- Kampanya, deneme ve "ilk ay" fiyatları okunmaz. Her servis için hangi alanın okunacağı ayrı tanımlanır.
- Aylık ve yıllık dönem her paket için sabit tanımlanır.

### 5.4 Onay
- Admin panelinde: eski fiyat, yeni fiyat, % fark, kaynak linki, kanıt kopyası. Butonlar: **Onayla / Reddet / Düzelt**.
- Onaylanınca: yeni fiyat yayınlanır, "Son değişim" güncellenir, o servisin alarmını kuranlara e-posta gider.

### 5.5 Geçmiş fiyatlar
- Kaynak öncelik sırası: (1) Internet Archive'daki resmi fiyat sayfası kopyası, (2) şirketin resmi duyurusu, (3) admin'in elle girdiği ve kanıt linki olan kayıt.
- Her geçmiş kaydın kaynak linki ve tarihi olmalı. Kaynaksız geçmiş fiyat girilemez.
- Admin panelinde "Geçmiş fiyat ekle" aracı: servis/paket seçilir, Internet Archive'da o sayfanın mevcut kopyaları tarihleriyle listelenir, admin bir kopyayı açıp fiyatı girer.

### 5.6 Duyurulan zam
- Resmi duyuru veya abonelere giden e-posta varsa admin "Duyurulan zam" ekleyebilir: yeni fiyat, geçerlilik tarihi, kaynak. Servis sayfasında ayrı bir kutuda gösterilir. Yürürlük tarihi gelince resmi sayfa kontrolüyle doğrulanır.

## 6. Zam alarmı (sadece e-posta)
- Kullanıcı servis seçer ve e-postasını girer → doğrulama e-postası → linke tıklayınca alarm aktif olur.
- Onaylı fiyat değişikliğinde e-posta gider: servis, paket, eski fiyat, yeni fiyat, % fark, kaynak.
- Her e-postada "alarmı kapat" ve "tüm alarmlarımı sil" linkleri olur.
- Bir e-posta adresi en fazla 30 servis takip edebilir. Alarm formunda rate limit olur.
- E-posta servisi: Resend (alternatifi Brevo). API anahtarı `.env` dosyasında durur.

## 7. Admin paneli (`/yonetim`)
- Giriş: e-posta + şifre + iki adımlı doğrulama (TOTP, Google Authenticator).
- **Onay bekleyenler** (ana ekran)
- **Kaynak sağlığı:** Her servisin son kontrol sonucu (✅ / 🔔 / ❌), başarısız olanlar üstte
- Servis / paket / kategori ekle ve düzenle
- Elle fiyat girişi (kanıt linki zorunlu)
- Geçmiş fiyat ekleme aracı
- Duyurulan zam ekleme
- Kullanıcı bildirimleri
- Alarm istatistikleri (sadece sayılar, e-posta listesi dışa aktarılmaz)

## 8. SEO
- Sayfalar sunucuda üretilir (Jinja2), fiyatlar HTML'in içinde gelir.
- Her servis sayfasının başlığı "{Servis} Üyelik Ücreti {Ay Yıl} — Güncel TL Fiyatları" formatında, meta açıklaması dinamik olur.
- `sitemap.xml` ve `robots.txt` otomatik üretilir.
- Temiz adresler: `/netflix`, `/kategori/muzik`

## 9. Kapsam dışı (ilk sürümde YOK)
- Kullanıcı hesabı, şifreli üyelik
- Yorum, forum, makale
- Ödeme, satış, affiliate link
- Mobil uygulama

## 10. Servis listesi
Kategoriler, servisler, paketler ve başlangıç fiyatları `seed.json` dosyasında. `dogrulandi: false` olan fiyatlar **yayına çıkmaz**, önce admin resmi sayfadan doğrular.
