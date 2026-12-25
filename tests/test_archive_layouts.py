"""Resmi sayfaların arşivdeki eski düzenleri."""

import json

import pytest

from app.fetchers.base import ParseError
from app.fetchers.app_store import in_app_purchases
from scripts.archive_layouts import modern_app_store, read_old

NETFLIX_TR = ("<h3>Ücretler (Türk Lirası) </h3><ul><li><b>Temel plan</b>: Ayda 149,99 TL</li><li><b>Standart plan</b>: Ayda 229,99 TL</li>"
              "<li><b>Premium plan</b>: Ayda 1.299,99 TL</li></ul>")
NETFLIX_EN = "<h3>Pricing (Turkish Lira)</h3><p>Basic: 99.99 TRY/month</p><p>Standard: 149.99 TRY/month</p><p>Premium: 199.99 TRY/month</p>"
ICLOUD = ("<p>Tanzanya (TZS) 50 GB: 1.900 TSh</p><p>Türkiye<sup>3</sup>&nbsp;(TL)<br><b>50 GB</b>:&nbsp;12,99&nbsp;TL<br><b>200GB</b>: 39,99 TL<br>"
          "<b>2TB</b>: 129,99 TL<br><b>6 TB</b>: 899,99 TL<br><b>12 TB</b>: 1799,99 TL</p>")


def test_old_layouts():
    assert read_old("netflix", NETFLIX_TR) == {"temel": "149.99", "standart": "229.99", "premium": "1299.99"}
    assert read_old("netflix", NETFLIX_EN) == {"temel": "99.99", "standart": "149.99", "premium": "199.99"}
    extra = NETFLIX_EN.replace("<p>Premium", "<p>Add 1 extra member for 129.99 / month</p><p>Premium")
    assert read_old("netflix", extra)["premium"] == "199.99"
    old = NETFLIX_TR.replace("plan", "Plan").replace("Ayda", "Aylık").replace("Premium", "Özel")
    assert read_old("netflix", old)["premium"] == "1299.99"
    assert read_old("icloud-plus", ICLOUD) == {"50gb": "12.99", "200gb": "39.99", "2tb": "129.99", "6tb": "899.99", "12tb": "1799.99"}


@pytest.mark.parametrize("slug, html", [
    ("netflix", NETFLIX_TR + NETFLIX_TR), ("netflix", NETFLIX_EN.replace("TRY", "USD")), ("netflix", ""),
    ("icloud-plus", ICLOUD.replace("Türkiye", "Umman")), ("spotify", NETFLIX_TR),
])
def test_unclear_page_is_not_guessed(slug, html):
    with pytest.raises(ParseError):
        read_old(slug, html)


OLD_2023 = ('<dl><dt class="x">In-App Purchases</dt><dd><ol><div><li><span class="t"><span class="u">Disney+ Premium</span></span>'
            '<span class="p">₺64,99</span></li><li><span class="t"><span>Claude Max 20x - Monthly</span></span><span>₺9.999,99</span></li></div></ol></dd></dl>')
OLD_2025 = ("<dl><dt>In-App Purchases</dt> <details><summary>Yes</summary> <ul><li><div><span>Disney+ Premium</span> <span>₺64,99</span></div></li>"
            "<li><div><span>Claude Max 20x - Monthly</span> <span>₺9.999,99</span></div></li></ul></details></dl>")


@pytest.mark.parametrize("html", [OLD_2023, OLD_2025])
def test_old_app_store_pages_are_read_with_current_reader(html):
    found = in_app_purchases(modern_app_store(html), "https://apps.apple.com/tr/app/x/id1")
    assert found == {"Disney+ Premium": {"₺64,99"}, "Claude Ultra - Monthly": {"₺9.999,99"}}
    assert modern_app_store("<p>yok</p>") is None and modern_app_store(html + html) is None


def test_old_amazon_and_first_icloud_layout():
    assert read_old("amazon-prime", "<p>49,90₺/ay yerine 24,90₺/ay. İlk 3 ay sonrasında Prime 49,90₺/ay. İptal</p>") == {"prime": "49.90"}
    first = "<p>Ücretsiz deneme süresi sona erdiğinde, Amazon Prime aylık sadece ₺39,00. Dilediğin zaman iptal edebilirsin.</p>"
    assert read_old("amazon-prime", first) == {"prime": "39.00"}
    with pytest.raises(ParseError):  # iki farklı tutar: hangisinin geçerli olduğu belli değil
        read_old("amazon-prime", first + "<p>İlk 3 ay sonrasında Prime 49,90₺/ay. İptal</p>")
    three = "<p>Türkiye 3 (TL) 50 GB : 6,49 TL 200 GB : 19,99 TL 2 TB : 64,99 TL Birleşik Arap Emirlikleri 3 (AED) 50 GB</p>"
    assert read_old("icloud-plus", three) == {"50gb": "6.49", "200gb": "19.99", "2tb": "64.99"}


def test_old_apple_music_layouts():
    table = "<p>Öğrenci 5 32,99 TL/ay Ücretsiz Deneyin Bireysel 59,99 TL/ay Ücretsiz Deneyin * Aile 6 99,99 TL/ay</p>"
    notes = ("<p>(1) Öğrenciler ayda 32,99 TL’ye Apple Music Öğrenci Üyeliği’ni seçebiliyor. (2) Bireysel aboneler ücretsiz deneme süresi "
             "bittikten sonra aylık 59,99 TL’lik fiyattan yararlanır. (3) Apple Music Aile Üyeliği ise ayda yalnızca 99,99 TL’ye sunuluyor.</p>")
    expected = {"ogrenci": "32.99", "bireysel": "59.99", "aile": "99.99"}
    assert read_old("apple-music", table) == read_old("apple-music", notes) == read_old("apple-music", table + notes) == expected
    assert read_old("apple-music", table.replace("59,99", "9,99") + notes) == {"ogrenci": "32.99", "aile": "99.99"}  # çelişen okunmaz


def test_old_hbo_max_layout():
    page = ("<p>Standart Aynı anda iki cihazda izleme Full HD 229,90 TL /ay PAKETİNİZİ SEÇİN Veya yılda 2.299 TL /yıl ödeyin "
            "Özel Dört cihazda izleme 4K UHD 299,90 TL /ay PAKETİNİZİ SEÇİN Veya yılda 2.999 TL /yıl ödeyin</p>")
    assert read_old("hbo-max", page) == {"standart": "229.90", "standart-yearly": "2299.00", "ozel": "299.90", "ozel-yearly": "2999.00"}
    with pytest.raises(ParseError):
        read_old("hbo-max", "<p>YAZ FIRSATI</p>" + page)


def test_missing_plans_are_completed_from_old_layout():
    from scripts.collect_history import complete
    page = "<p>Apple Music Aile Üyeliği ise ayda yalnızca 99,99 TL’ye sunuluyor. Bireysel aboneler aylık 59,99 TL</p>"
    assert complete("apple-music", page, {"aile": "99.99"}) == {"aile": "99.99", "bireysel": "59.99"}
    assert complete("apple-music", "<p>-</p>", {"aile": "99.99"}) == {"aile": "99.99"}
    with pytest.raises(ParseError):
        complete("apple-music", page, {"aile": "149.99"})


def test_old_s_sport_plus_yearly_price():
    page = "<p>199 ₺ / AYLIK Kurulum Yok, 108.25 ₺ / AYLIK Kurulum Yok, Yıllık Tek Çekim 1.299TL’dir. Fiyatlara</p>"
    assert read_old("s-sport-plus", page) == {"yillik": "1299.00"}
    assert read_old("s-sport-plus", "<p>24.99 ₺ / AYLIK Yıllık Tek Çekim 299.99 TL’dir.</p>") == {"yillik": "299.99"}
    with pytest.raises(ParseError):  # aylık karşılığı tutmuyor
        read_old("s-sport-plus", page.replace("108.25", "99.00"))


def mubi_page(month="₺169", year="₺1.500", shown="₺169", go=False):
    plans = {"month": {"price": month, "renewal_period": "month", "includes_mubi_go": go},
             "year": {"price": year, "renewal_period": "year", "includes_mubi_go": False}}
    data = json.dumps({"props": {"initialState": {"user": {"subscriptionPlans": plans}}}})
    return f'<p>Aylık ücret {shown} /ay</p><script id="__NEXT_DATA__" type="application/json">{data}</script>'


def test_old_mubi_page_is_read_from_page_data():
    assert read_old("mubi", mubi_page()) == {"standart": "169.00", "standart-yillik": "1500.00"}
    for page in (mubi_page("$14.99", "$119.88", "$14.99"), mubi_page(shown="₺229"), mubi_page(go=True), "<p>₺169 /ay</p>"):
        with pytest.raises(ParseError):
            read_old("mubi", page)


def app_store_page(*rows):
    items = "".join(f"<li><span>{name}</span><span>{price}</span></li>" for name, price in rows)
    return f"<dl><dt>In-App Purchases</dt><dd><ul>{items}</ul></dd></dl>"


def test_chatgpt_plus_is_the_smaller_price_above_go():
    go, plus, other = ("ChatGPT Go", "₺249,99"), ("ChatGPT Plus", "₺499,99"), ("ChatGPT Plus", "₺8.999,99")
    assert read_old("chatgpt", app_store_page(plus, go, other)) == read_old("chatgpt", app_store_page(plus)) == {"plus": "499.99"}
    for rows in ((go,), (plus, ("ChatGPT Plus", "₺599,99")), (plus, ("ChatGPT Go", "₺599,99")), (plus, other, ("ChatGPT Plus", "₺1,00"))):
        with pytest.raises(ParseError):
            read_old("chatgpt", app_store_page(*rows))


def test_old_xbox_page_has_pc_game_pass():
    page = "<p>Core 79,99 ₺/ay ŞİMDİ KATIL PC Game Pass 159,00 ₺/ay 5,90 ₺ için 1 ay</p>"
    assert read_old("xbox-game-pass", page) == {"pc": "159.00"}
    with pytest.raises(ParseError):
        read_old("xbox-game-pass", page + "<p>ŞİMDİ KATIL PC Game Pass 209,00 ₺/ay</p>")


def test_old_storytel_and_apple_arcade_pages():
    card = "Sınırsız Sınırsızca dinlemek ve okumak isteyenler için. ₺{} /ay 1 hesap"
    page = f"<p>ilk 2 ay ₺124,99/ay avantajı {card.format('249.99')} Aile (2 hesap) ₺379.99 /ay 2 hesap</p>"
    assert read_old("storytel", page) == read_old("storytel", page.replace("/ay 1 hesap", "/ay İLK AY ₺49,99 1 hesap")) == {"bireysel": "249.99"}
    assert read_old("apple-arcade", "<p>(1) Apple Arcade aboneliği ayda 69,99 TL. Aile İçi Paylaşım</p>") == {"bireysel": "69.99"}
    assert read_old("apple-arcade", "<p>Ücretsiz deneme süresi bittikten sonra aylık 39,99 TL üyelik ücreti alınır.</p>") == {"bireysel": "39.99"}
    with pytest.raises(ParseError):
        read_old("storytel", page + f"<p>{card.format('329.99')}</p>")


def adobe_offer(currency="TRY", price=478.8, **details):
    return json.dumps({"resolvedOffers": [{
        "offerSelectorIds": ["MzCpF9nUi8rEzyW-9slEUwtRenS69PRW5fp84a93uK4"], "term": "MONTHLY", "commitment": "YEAR", "offerType": "BASE",
        "priceDetails": {"price": price, "taxDisplay": "TAX_INCLUSIVE_DETAILS", **details},
        "analytics": json.dumps({"currencyCode": currency})}]})


def test_old_adobe_price_data():
    assert read_old("adobe-cc", adobe_offer()) == {"photo": "478.80"}
    for text in (adobe_offer("USD"), adobe_offer(priceWithoutDiscount=669.0), adobe_offer(taxDisplay="TAX_EXCLUSIVE"), "{}", "<p>yok</p>"):
        with pytest.raises(ParseError):  # TL değil, indirimli, KDV hariç, tanınmayan
            read_old("adobe-cc", text)
