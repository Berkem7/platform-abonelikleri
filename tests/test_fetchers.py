"""Fiyat okuyucuları: kayıtlı gerçek sayfalardan okuma, ortak doğrulama ve sitelere saygı kuralları.

Testler internete çıkmaz. Fixture'lar resmi sayfalardan 5 Aralık 2026'da bir kez indirildi;
sayfa yapısı değişince bu testler bozulur ve okuyucunun güncellenmesi gerektiğini gösterir.
"""

import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import mkdtemp

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session, sessionmaker

from app.evidence import find, read_text
from app.config import get_settings
from app.fetchers import FETCHERS, get_fetcher
from app.fetchers.base import (
    HOST_GAP,
    MAX_RETRIES,
    SLOW_DOWN_WAIT,
    BlockedError,
    CopyUnavailableError,
    FetchError,
    FetchResult,
    NotListedError,
    PageClient,
    ParseError,
    RateLimitedError,
    RobotsDisallowedError,
    Verdict,
    parse_tr_amount,
    run_fetcher,
    save_evidence,
    user_agent,
    validate,
)
from app.fetchers.browser import same_site
from app.fetchers.apple_arcade import AppleArcadeFetcher
from app.fetchers.amazon_prime import AmazonPrimeFetcher
from app.fetchers.apple_music import AppleMusicFetcher
from app.fetchers.app_store import NOT_LISTED, in_app_purchases
from app.fetchers.claude import ClaudeFetcher
from app.fetchers.deezer import DeezerFetcher
from app.fetchers.google_one import GoogleAIFetcher, GoogleOneFetcher
from app.fetchers.midjourney import MidjourneyFetcher
from app.fetchers.hbomax import HBOMaxFetcher
from app.fetchers.icloud import ICloudFetcher
from app.fetchers.microsoft365 import Microsoft365Fetcher
from app.fetchers.mubi import MubiFetcher
from app.fetchers.netflix import NetflixFetcher
from app.fetchers.snapchat_plus import SnapchatPlusFetcher
from app.fetchers.spotify import SpotifyFetcher
from app.fetchers.ssport_plus import SSportPlusFetcher
from app.fetchers.storytel import StorytelFetcher
from app.fetchers.telegram_premium import TelegramPremiumFetcher
from app.fetchers.x_premium import XPremiumFetcher
from app.models.enums import Channel, Currency, Period, SourceType
from scripts import fetch_prices
from scripts.seed import DEFAULT_SEED_PATH, load_seed, run_seed

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    if not FIXTURES.is_dir():  # kaydedilmiş sayfalar GitHub deposunda yok (ilgili şirketlere ait)
        pytest.skip("tests/fixtures yok", allow_module_level=True)
    return (FIXTURES / name).read_text(encoding="utf-8")


# Sadece Türkiye'de hizmet veren servisler: sitelerinde ayrıca /tr yolu yok
TURKEY_ONLY_SERVICES = {"trendyol-plus", "amazon-prime", "s-sport-plus", "tivibu", "exxen", "exxen-spor", "bein-connect",
                        "geforce-now", "ubisoft-plus"}  # amazon.com.tr

# Her okuyucunun gerçek sayfadan kaydedilmiş örneği (yeni okuyucu eklenince buraya da eklenir)
FIXTURE_FOR = {
    "microsoft-365": ("microsoft365.html", "microsoft365_basic.html"),
    "icloud-plus": "icloud_plus.html",
    "spotify": "spotify.html",
    "netflix": "netflix.html",
    "hbo-max": ("hbomax.html", "hbomax_contract.html"),
    "mubi": "mubi.html",
    "apple-music": "apple_music.html",
    "deezer": "deezer.html",
    "apple-arcade": "apple_arcade.html",
    "google-one": "google_one.html",
    "s-sport-plus": "ssport_plus.html",
    "google-ai": ("google_one.html", "google_student_offer.html", "google_ai_subscriptions.html"),
    "claude": ("claude_app_store.html", "claude_pricing.html"),  # çok sayfalı: fetcher.urls sırasıyla
    "midjourney": "midjourney.html",
    "amazon-prime": ("amazon_prime.html", "amazon_prime_help.html"),
    "storytel": "storytel.html",
    "x-premium": "x_premium.html",
    "snapchat-plus": "snapchat_plus.html",
    "telegram-premium": "telegram_premium.html",
    "chatgpt": ("chatgpt_app_store.html", "chatgpt_pricing.html"),
    "perplexity": "perplexity_app_store.html",
    "disney-plus": ("disney_plus_app_store.html", "disney_plus_help.html"),
    "gain": "gain_app_store.html",
    "notion": ("notion_app_store.html", "notion_pricing.html"),
    "dropbox": ("dropbox_app_store.html", "dropbox_plans.html"),
    "canva": "canva_app_store.html",
    "babbel": "babbel_app_store.html",
    "tod": "tod_app_store.html",
    "tv-plus": ("tv_plus_app_store.html", "tv_plus_app_store.html"),  # iPhone ve iPad sayfası
    "fizy": ("fizy_app_store.html", "fizy_texts.json"),
    "youtube-premium": "youtube_premium.html",
    "ps-plus": "ps_plus.html",
    "tivibu": "tivibu.html",
    "xbox-game-pass": "xbox_game_pass.html",
    "ea-play": ("ea_play_xbox.html", "ea_play_ea.html"),
    "tabii": "tabii.html",
    "github-copilot": ("github_app_store.html", "github_copilot.html"),
    "adobe-cc": ("adobe_cards.json", "adobe_photo.json", "adobe_cc_pro.json"),
    "exxen": "exxen.html",
    "exxen-spor": "exxen.html",
    "bein-connect": "bein_connect.html",
    "linkedin-premium": ("linkedin_app_store.html", "linkedin_app_store.html"),  # iPhone ve iPad sayfası
    "duolingo": ("duolingo_app_store.html", "duolingo_ipad.html"),
    "trendyol-plus": ("trendyol_plus.html", "trendyol_plus_yazilar.txt"),
    "suno": "suno_app_store.html",
    "character-ai": "character_ai_app_store.html",
    "poe": "poe_app_store.html",
    "runway": "runway_app_store.html",
    "elevenlabs": ("elevenlabs_app_store.html", "elevenlabs_pricing.html"),
    # 23.12.2026: sayfaların betikleri ve ziyaretçi bilgileri çıkarıldı, fiyatın durduğu bölüm aynen kaldı
    "zoom": "zoom_app_store.html",
    "todoist": "todoist_app_store.html",
    "goodnotes": "goodnotes_app_store.html",
    "crunchyroll": "crunchyroll_app_store.html",
    "d-smart-go": "dsmart_go_app_store.html",
    "muud": "muud_app_store.html",
    "lifebox": "lifebox_app_store.html",
    "meta-verified": "instagram_app_store.html",
    "capcut": "capcut.html",
    "grammarly": "grammarly.html",
    "geforce-now": "gameplus_gfn.html",
    "ubisoft-plus": "gameplus_ubisoft.html",
    "nba-league-pass": "nba_league_pass.html",
    "strava": ("strava_app_store.html", "strava.html"),
    "uber-one": "uber_one.html",
    "coursera-plus": ("coursera_app_store.html", "coursera_plus.html"),
    # 23.12.2026: sayfanın sadece fiyatların durduğu bölümü
    "adguard": "adguard_app_store.html",
    "beautyplus": "beautyplus_app_store.html",
    "bitdefender": "bitdefender_app_store.html",
    "diyetkolik": "diyetkolik_app_store.html",
    "getcontact": "getcontact_app_store.html",
    "hevy": "hevy_app_store.html",
    "inshot": "inshot_app_store.html",
    "meditopia": "meditopia_app_store.html",
    "picsart": "picsart_app_store.html",
    "vn": "vn_app_store.html",
    "vsco": "vsco_app_store.html",
    "1password": "onepassword_app_store.html",
    "myfitnesspal": "myfitnesspal.html",
    "hepsiburada-premium": "hepsiburada_premium.html",  # arşiv kopyası, 14.12.2026
    "grok": "grok_plans.html",
}

COPY_STAMP = "20261130120000"  # testlerdeki arşiv kopyasının anı (FakeSite saati 5 Aralık 2026)

# Ülkeye özel sayfası olmayan, fiyatı her yerde USD olan resmi sayfalar
GLOBAL_USD_PAGES = {
    "https://www.grammarly.com/plans",
    "https://www.coursera.org/courseraplus",
    "https://claude.com/pricing",
    "https://elevenlabs.io/pricing",
    "https://docs.midjourney.com/hc/en-us/articles/27870484040333-Comparing-Midjourney-Plans",
    "https://www.ea.com/ea-play",
    "https://github.com/features/copilot/plans",
    "https://www.notion.com/pricing",
    "https://www.dropbox.com/plans?billing=monthly",
}


# Adresinde /tr olmayan, ülkeyi kendisi seçen sayfalar: okuyucu "TRY" veya "Türkiye" yazmıyorsa fiyatı okumaz
COUNTRY_CHECKED_PAGES = {"https://www.nba.com/league-pass-purchase", "https://www.strava.com/pricing", "https://grok.com/plans"}


def fixture_pages(slug: str) -> list[str]:
    """Okuyucunun her sayfası için kayıtlı HTML (fetcher.urls sırasıyla)."""
    names = FIXTURE_FOR[slug]
    return [fixture(n) for n in ((names,) if isinstance(names, str) else names)]


def fixture_urls(slug: str) -> list[str]:
    """fixture_pages ile aynı sırada adresler; yazıları ayrı dosyada olan sayfada o dosya sondadır."""
    fetcher = get_fetcher(slug)
    linked = fetcher.linked_url(fixture_pages(slug)[0])
    copies = [f"https://web.archive.org/web/{COPY_STAMP}/{url}" for url in fetcher.archived_pages]
    return [*fetcher.urls, *([linked] if linked else []), *copies]


def copy_list(url: str, stamp: str = COPY_STAMP) -> tuple[int, str]:
    """Internet Archive'ın kopya listesi cevabı."""
    return 200, json.dumps([["timestamp", "original"], [stamp, url]])


def fixture_responses(slug: str, *replaced: str | None) -> list[tuple[int, str]]:
    """Servisin bütün istekleri sırayla: her arşiv kopyasından önce kopya listesi istenir."""
    fetcher, pages = get_fetcher(slug), fixture_pages(slug)
    pages = [new if new is not None else old for old, new in zip(pages, [*replaced, *[None] * len(pages)])]
    first_copy = len(pages) - len(fetcher.archived_pages)
    responses = [(200, p) for p in pages[:first_copy]]
    for url, page in zip(fetcher.archived_pages, pages[first_copy:], strict=True):
        responses += [copy_list(url), (200, page)]
    return responses


def amounts(results: list[FetchResult]) -> dict[str, str]:
    return {r.plan_key: str(r.amount) for r in results}


# ---------- Gerçek sayfalardan okuma ----------


def test_microsoft365_reads_price_headings():
    f = Microsoft365Fetcher()
    results = f.parse(fixture("microsoft365.html"), f.url)
    assert amounts(results) == {
        "bireysel-monthly": "329.99", "bireysel-yearly": "3299.99",
        "aile-monthly": "409.99", "aile-yearly": "4099.99",
        "premium-monthly": "719.99", "premium-yearly": "7199.99",
    }
    assert all(r.currency == Currency.TRY for r in results)
    assert {r.period for r in results if r.plan_key.endswith("yearly")} == {Period.YEARLY}
    assert "Microsoft 365 Aile: ₺409,99/ay" in next(r for r in results if r.plan_key == "aile-monthly").raw_snippet


def test_microsoft365_skips_discounted_card():
    # Bireysel aylık kartına üstü çizili eski fiyat ekle (kampanya görünümü)
    html, count = re.subn(
        r'(<div class="msa-original-price sku1-original-price ">)(</div>\s*<div class="h4 sku1price price-heading ">\s*₺329,99/ay)',
        r"\1₺399,99\2",
        fixture("microsoft365.html"),
        count=1,
    )
    assert count == 1
    keys = amounts(Microsoft365Fetcher().parse(html, ""))
    assert "bireysel-monthly" not in keys  # kampanya fiyatı okunmaz
    assert keys["bireysel-yearly"] == "3299.99"


def test_microsoft365_basic_comes_from_its_own_page():
    page = fixture("microsoft365_basic.html")
    read = lambda html: {k: v for k, v in amounts(read_all("microsoft-365", None, html)[1]).items() if "temel" in k}
    assert read(page) == {"temel-monthly": "76.99", "temel-yearly": "779.99"}
    assert read(page.replace(">/yıl<", ">/ay<")) == {}  # dönem belirsizse okunmaz
    f, results = read_all("microsoft-365", None, "<html></html>")
    assert len(results) == 6 and f.page_errors  # diğer paketler yine okunur


def test_duolingo_rotating_list_is_not_guessed():
    rotated, iphone, ipad = (fixture(f"duolingo_{n}.html") for n in ("rotated", "app_store", "ipad"))

    def read(*pages):
        f = get_fetcher("duolingo")
        return amounts(f.parse_pages(list(zip(f.urls, pages, strict=True))))

    # Paket hangi sayfada görünürse oradan okunur
    for pages in ((iphone, ipad), (rotated, ipad), (iphone, rotated), (iphone, ""), (iphone, "<html></html>")):
        assert read(*pages) == {"family-yearly": "1439.99"}
    for pages in ((rotated, rotated), (rotated, "")):
        with pytest.raises(NotListedError):
            read(*pages)
    with pytest.raises(ParseError, match="farklı"):
        read(iphone, ipad.replace("₺1.439,99", "₺1.799,99"))


def test_full_app_store_list_may_leave_a_package_out():
    """24 Aralık 2026: AdGuard'ın 10 satırlık listesinde Kişisel yıllık o açılışta yoktu; bir gün önce vardı."""
    fetcher, html = get_fetcher("adguard"), fixture("adguard_rotated.html")
    results = fetcher.parse_pages([(fetcher.url, html)])
    assert amounts(results) == {"personal-monthly": "149.99", "family-monthly": "399.99", "family-yearly": "3499.99"}
    checks = {c.spec.key: c for c in validate(fetcher, results, {})}
    assert (checks["personal-yearly"].verdict, checks["personal-yearly"].reason) == (Verdict.SKIPPED, NOT_LISTED)


def test_package_missing_from_a_short_list_is_reported_at_once():
    fetcher = get_fetcher("adguard")
    html = re.sub(r"(<li\b.*?</li>)", lambda m: "" if "Test subscription" in m[1] else m[1], fixture("adguard_app_store.html"), flags=re.S)
    html = html.replace("AdGuard: Personal Annual", "AdGuard: Başka")
    results = fetcher.parse_pages([(fetcher.url, html)])
    checks = {c.spec.key: c for c in validate(fetcher, results, {})}
    assert checks["personal-yearly"].verdict == Verdict.MISSING


def test_app_store_list_without_any_of_our_packages():
    fetcher = get_fetcher("adguard")
    html = re.sub("AdGuard: (Personal|Family)", "AdGuard: Başka", fixture("adguard_rotated.html"))
    with pytest.raises(NotListedError):
        fetcher.parse_pages([(fetcher.url, html)])


def test_microsoft365_structure_change_fails():
    html = fixture("microsoft365.html").replace("price-heading", "fiyat-basligi")
    with pytest.raises(ParseError, match="sayfa yapısı değişmiş"):
        Microsoft365Fetcher().parse(html, "")


def test_icloud_reads_turkey_row():
    f = ICloudFetcher()
    results = f.parse(fixture("icloud_plus.html"), f.url)
    assert amounts(results) == {
        "50gb": "49.99", "200gb": "169.99", "2tb": "549.99", "6tb": "1699.99", "12tb": "3399.99",
    }
    assert "Türkiye³ (TRY) | 6 TB: 1699,99 TL" in next(r for r in results if r.plan_key == "6tb").raw_snippet


def test_icloud_requires_exactly_one_turkey_row():
    html = fixture("icloud_plus.html")
    with pytest.raises(ParseError, match="0 kez"):
        ICloudFetcher().parse(html.replace("T&uuml;rkiye", "Turkiye"), "")
    row_start = html.index("<tr><th", html.index("T&uuml;rkiye") - 400)
    row = html[row_start : html.index("</tr>", row_start) + 5]
    with pytest.raises(ParseError, match="2 kez"):
        ICloudFetcher().parse(html.replace(row, row + row, 1), "")


def test_spotify_reads_regular_prices_and_ignores_campaigns():
    f = SpotifyFetcher()
    results = f.parse(fixture("spotify.html"), f.url)
    # Bireysel "İlk 3 ay ücretsiz", Öğrenci "İlk 1 ay ücretsiz": kalıcı fiyatlar alınır
    assert amounts(results) == {"bireysel": "115.00", "ogrenci": "60.00", "duo": "159.00", "aile": "199.00"}
    assert "59" not in {r.amount for r in results}  # "3 ay boyunca ₺59" kampanyası okunmadı


def test_spotify_card_with_only_campaign_price_is_not_guessed():
    html = fixture("spotify.html").replace("Sonra ayda ₺115</p>", "Kampanyayı kaçırma</p>")
    keys = amounts(SpotifyFetcher().parse(html, ""))
    assert "bireysel" not in keys and keys["duo"] == "159.00"


def test_spotify_price_change_is_read():
    html = fixture("spotify.html").replace("₺159 / ay", "₺179 / ay")
    assert amounts(SpotifyFetcher().parse(html, ""))["duo"] == "179.00"


def test_spotify_structure_change_fails():
    with pytest.raises(ParseError, match="Plan kartları"):
        SpotifyFetcher().parse("<html><body><h1>Spotify</h1></body></html>", "")


def test_netflix_reads_turkish_lira_list():
    f = NetflixFetcher()
    results = f.parse(fixture("netflix.html"), f.url)
    assert amounts(results) == {"temel": "259.99", "standart": "389.99", "premium": "499.99"}
    assert all(r.currency == Currency.TRY and r.period == Period.MONTHLY for r in results)
    assert "Ücretler (Türk Lirası) | Premium plan: Ayda 499,99 TL" in results[2].raw_snippet
    assert Decimal("129.99") not in {r.amount for r in results}  # "ek üye" ücreti paket değil


def test_netflix_price_change_is_read():
    html = fixture("netflix.html").replace("Ayda 389,99 TL", "Ayda 429,99 TL")
    assert amounts(NetflixFetcher().parse(html, ""))["standart"] == "429.99"


def test_netflix_ignores_lines_outside_pattern():
    html = fixture("netflix.html")
    # Kampanya veya başka para birimi: kalıba uymaz, o paket okunmaz (tahmin edilmez)
    campaign = html.replace(": Ayda 259,99 TL", ": İlk ay 99,99 TL, sonra ayda 259,99 TL")
    assert "temel" not in amounts(NetflixFetcher().parse(campaign, ""))
    usd = html.replace(": Ayda 259,99 TL", ": Ayda 9,99 USD")
    assert "temel" not in amounts(NetflixFetcher().parse(usd, ""))


def test_netflix_conflicting_lines_are_not_guessed():
    html = fixture("netflix.html")
    line_end = html.index("Ayda 259,99 TL") + len("Ayda 259,99 TL")
    item_start = html.rindex("<li", 0, line_end)
    item = html[item_start : html.index("</li>", line_end) + 5]
    twice = html.replace(item, item + item.replace("259,99", "279,99"), 1)
    assert "temel" not in amounts(NetflixFetcher().parse(twice, ""))
    assert "standart" in amounts(NetflixFetcher().parse(twice, ""))


def test_netflix_requires_lira_heading():
    with pytest.raises(ParseError, match="0 kez"):
        NetflixFetcher().parse(fixture("netflix.html").replace("Ücretler (Türk Lirası)", "Ücretler"), "")
    with pytest.raises(ParseError, match="0 kez"):
        NetflixFetcher().parse("<html><body><h1>Netflix</h1></body></html>", "")


HBO_STANDART = '<span aria-label="Standart" aria-level="3" data-testid="plan-card-title"'


def test_hbomax_reads_regular_monthly_prices():
    f = HBOMaxFetcher()
    results = f.parse(fixture("hbomax.html"), f.url)
    # Reklamlı Temel kartında "tanışma teklifi" var; okunmaz
    assert amounts(results) == {"standart": "259.90", "ozel": "349.90"}
    assert all(r.period == Period.MONTHLY and r.currency == Currency.TRY for r in results)
    assert results[1].raw_snippet == "Aylık | Özel: ₺349,90 / ay"
    assert {Decimal("159.90"), Decimal("199.90")}.isdisjoint({r.amount for r in results})
    # Kampanyalı kart sebebiyle raporlanır (tahmin edilmez)
    [temel] = [c for c in validate(f, results, {}) if c.spec.key == "reklamli-temel"]
    assert temel.verdict == Verdict.SKIPPED and "kampanya" in temel.reason


def test_hbomax_price_change_is_read():
    html = fixture("hbomax.html").replace("₺259,90", "₺289,90")
    assert amounts(HBOMaxFetcher().parse(html, ""))["standart"] == "289.90"


def test_hbomax_campaign_card_is_not_read():
    html = fixture("hbomax.html")
    badge = '<span data-testid="plan-card-badge">TANIŞMA TEKLİFİ</span>'
    with_badge = html.replace(HBO_STANDART, badge + HBO_STANDART, 1)
    assert "standart" not in amounts(HBOMaxFetcher().parse(with_badge, ""))
    discount = html.replace("₺259,90", '₺259,90</span><span>₺199,90', 1)  # iki fiyat: üstü çizili + indirimli
    assert "standart" not in amounts(HBOMaxFetcher().parse(discount, ""))


def test_hbomax_requires_monthly_tab_selected():
    html = (fixture("hbomax.html")
            .replace('aria-label="aylık" aria-selected="true"', 'aria-label="aylık" aria-selected="false"')
            .replace('aria-label="yıllık" aria-selected="false"', 'aria-label="yıllık" aria-selected="true"'))
    with pytest.raises(ParseError, match="Aylık"):
        HBOMaxFetcher().parse(html, "")


def test_hbomax_duplicate_card_is_not_guessed():
    html = fixture("hbomax.html").replace('aria-label="Özel" aria-level="3" data-testid="plan-card-title"',
                                          'aria-label="Standart" aria-level="3" data-testid="plan-card-title"')
    html = html.replace(">Özel</span>", ">Standart</span>")
    assert amounts(HBOMaxFetcher().parse(html, "")) == {}


def test_hbomax_structure_change_fails():
    with pytest.raises(ParseError):
        HBOMaxFetcher().parse("<html><body><h1>HBO Max</h1></body></html>", "")


MUBI_STUDENT = '"price":"₺129","price_in_cents":12900,"price_currency":"TRY"'


def test_mubi_reads_structured_plans():
    f = MubiFetcher()
    results = {r.plan_key: r for r in f.parse(fixture("mubi.html"), f.url)}
    assert {k: (str(r.amount), r.period) for k, r in results.items()} == {
        "standart": ("229.00", Period.MONTHLY),
        "standart-yillik": ("1980.00", Period.YEARLY),
        "ogrenci": ("129.00", Period.MONTHLY),
    }
    assert results["standart-yillik"].raw_snippet == "subscriptionPlans.year: ₺1.980 (yıllık, TRY)"


def test_mubi_price_change_needs_visible_and_structured_match():
    html = fixture("mubi.html")
    visible_only = html.replace(">₺229</div>", ">₺249</div>")
    with pytest.raises(ParseError, match="uyuşmuyor"):
        MubiFetcher().parse(visible_only, "")
    both = visible_only.replace('"price":"₺229","price_in_cents":22900', '"price":"₺249","price_in_cents":24900')
    assert amounts(MubiFetcher().parse(both, ""))["standart"] == "249.00"


def test_mubi_skips_non_try_or_inconsistent_plan():
    html = fixture("mubi.html")
    usd = html.replace(MUBI_STUDENT, MUBI_STUDENT.replace('"TRY"', '"USD"'))
    assert "ogrenci" not in amounts(MubiFetcher().parse(usd, ""))
    conflict = html.replace(MUBI_STUDENT, MUBI_STUDENT.replace("12900", "13900"))  # metin ₺129, kuruş ₺139
    assert "ogrenci" not in amounts(MubiFetcher().parse(conflict, ""))
    wrong_period = html.replace('"price":"₺1.980","price_in_cents":198000,"price_currency":"TRY","effective_monthly_price":"₺165","savings_percent":"%28","renewal_period":"year"',
                                '"price":"₺1.980","price_in_cents":198000,"price_currency":"TRY","effective_monthly_price":"₺165","savings_percent":"%28","renewal_period":"month"')
    assert "standart-yillik" not in amounts(MubiFetcher().parse(wrong_period, ""))


def test_mubi_structure_change_fails():
    html = fixture("mubi.html")
    with pytest.raises(ParseError, match="__NEXT_DATA__"):
        MubiFetcher().parse(html.replace('id="__NEXT_DATA__"', 'id="veri"'), "")
    with pytest.raises(ParseError, match="0 kez"):
        MubiFetcher().parse(html.replace(">MUBI Classic</th>", ">MUBI Go</th>"), "")


def test_apple_music_reads_plan_cards():
    f = AppleMusicFetcher()
    results = f.parse(fixture("apple_music.html"), f.url)
    assert amounts(results) == {"bireysel": "89.99", "ogrenci": "49.99", "aile": "149.99"}
    # iCloud+ abonelerine özel indirimli fiyatlar okunmaz; dipnot işaretleri metne karışmaz
    assert {Decimal("79.99"), Decimal("134.99")}.isdisjoint({r.amount for r in results})
    assert results[0].raw_snippet == "Bireysel: Ayda sadece 89,99 TL. Yeni aboneler için ilk ay teklifi ile."


def test_apple_music_price_change_needs_matching_footnote():
    html = fixture("apple_music.html")
    only_card = html.replace("sadece 149,99\xa0TL.", "sadece 169,99\xa0TL.")
    assert "aile" not in amounts(AppleMusicFetcher().parse(only_card, ""))  # dipnot hâlâ 149,99: okunmaz
    both = only_card.replace("sonra aylık 149,99\xa0TL", "sonra aylık 169,99\xa0TL")
    assert amounts(AppleMusicFetcher().parse(both, ""))["aile"] == "169.99"


def test_apple_music_campaign_headline_is_not_read():
    html = fixture("apple_music.html").replace("49,99\xa0TL ile ekstra", "49,99\xa0TL, ilk 3 ay %50 indirim ile ekstra")
    assert "ogrenci" not in amounts(AppleMusicFetcher().parse(html, ""))


def test_apple_music_structure_change_fails():
    with pytest.raises(ParseError, match="section#plans"):
        AppleMusicFetcher().parse(fixture("apple_music.html").replace('id="plans"', 'id="paketler"'), "")


def test_deezer_reads_monthly_cards():
    f = DeezerFetcher()
    results = f.parse(fixture("deezer.html"), f.url)
    assert amounts(results) == {"bireysel": "59.99", "duo": "79.99", "aile": "99.99"}
    assert results[0].raw_snippet == "Aylık | Premium: sonrasında ayda 59,99 TL"
    # Yıllık panel (539,99 / 45,00 "yıllık ödendiğinde aylık") okunmaz
    assert {Decimal("539.99"), Decimal("45.00")}.isdisjoint({r.amount for r in results})


def test_deezer_price_change_is_read():
    html = fixture("deezer.html").replace("sonrasında ayda 79,99 TL", "sonrasında ayda 89,99 TL")
    assert amounts(DeezerFetcher().parse(html, ""))["duo"] == "89.99"


def test_deezer_campaign_card_is_skipped():
    html = fixture("deezer.html").replace("sonrasında ayda 99,99 TL", "sonrasında ayda 99,99 TL</a><span>%50 indirim</span><a>", 1)
    f = DeezerFetcher()
    results = f.parse(html, "")
    assert "aile" not in amounts(results)
    assert "kampanya" in f.skip_reasons["aile"]


def test_deezer_requires_monthly_tab():
    html = fixture("deezer.html").replace('aria-controls="tab-monthly"\n                    aria-selected="true"',
                                          'aria-controls="tab-monthly"\n                    aria-selected="false"')
    with pytest.raises(ParseError, match="Aylık"):
        DeezerFetcher().parse(html, "")


def test_apple_arcade_reads_faq_price():
    f = AppleArcadeFetcher()
    [result] = f.parse(fixture("apple_arcade.html"), f.url)
    assert result.amount == Decimal("69.99") and result.period == Period.MONTHLY
    assert result.raw_snippet == "SSS: Apple Arcade aboneliği ayda 69,99 TL."


def test_apple_arcade_price_change_and_ambiguity():
    html = fixture("apple_arcade.html")
    changed = html.replace("69,99", "79,99")  # sayfada tek geçiyor
    assert amounts(AppleArcadeFetcher().parse(changed, ""))["bireysel"] == "79.99"
    twice = html.replace('"Abonelik ücreti ne kadar?"', '"Abonelik ücreti ne kadar? Apple Arcade aboneliği ayda 39,99 TL."')
    with pytest.raises(ParseError, match="2 kez"):
        AppleArcadeFetcher().parse(twice, "")
    with pytest.raises(ParseError, match="FAQPage"):
        AppleArcadeFetcher().parse(html.replace('"FAQPage"', '"WebPage"'), "")


def test_google_one_reads_by_sku():
    f = GoogleOneFetcher()
    results = f.parse(fixture("google_one.html"), f.url)
    assert amounts(results) == {"basic-100gb": "84.99", "2tb": "359.99"}  # g1.2tb: "Google AI Plus (2 TB)"
    assert Decimal("869.99") not in {r.amount for r in results}  # 5 TB (g1.2tb.ai) bu serviste paket değil


def test_google_one_price_change_needs_card_and_button_match():
    html = fixture("google_one.html")
    button_only = html.replace('data-formatted-price="₺84,99/ay"', 'data-formatted-price="₺94,99/ay"')
    assert "basic-100gb" not in amounts(GoogleOneFetcher().parse(button_only, ""))
    both = html.replace("₺84,99/ay", "₺94,99/ay")
    assert amounts(GoogleOneFetcher().parse(both, ""))["basic-100gb"] == "94.99"


def test_google_one_requires_monthly_period():
    html = (fixture("google_one.html")
            .replace('data-period="2" jslog', 'data-period="2" data-x jslog'))
    html = re.sub(r'(data-period="2"[^>]*aria-pressed=")true(")', r"\1false\2", html)
    with pytest.raises(ParseError, match="Aylık"):
        GoogleOneFetcher().parse(html, "")


def test_ssport_plus_reads_monthly_and_yearly():
    f = SSportPlusFetcher()
    results = {r.plan_key: r for r in f.parse(fixture("ssport_plus.html"), f.url)}
    assert (results["aylik"].amount, results["aylik"].period) == (Decimal("399.00"), Period.MONTHLY)
    # Yıllık: aylık karşılık (233.25) değil, tek çekim tutarı
    assert (results["yillik"].amount, results["yillik"].period) == (Decimal("2799.00"), Period.YEARLY)


def test_ssport_plus_yearly_must_match_monthly_equivalent():
    html = fixture("ssport_plus.html").replace("Yıllık Tek Çekim 2.799TL", "Yıllık Tek Çekim 2.999TL")
    f = SSportPlusFetcher()
    assert "yillik" not in amounts(f.parse(html, ""))
    assert "uyuşmuyor" in f.skip_reasons["yillik"]
    both = html.replace("233.25 ₺", "249.92 ₺")  # 249,92 × 12 = 2.999,04 (kuruş farkı kabul)
    assert amounts(SSportPlusFetcher().parse(both, ""))["yillik"] == "2999.00"


def test_ssport_plus_campaign_and_commitment():
    html = fixture("ssport_plus.html")
    campaign = html.replace("<li> Kolay İptal </li>", "<li> Kolay İptal </li><li>İlk 3 ay %50 indirim</li>", 1)
    f = SSportPlusFetcher()
    assert "aylik" not in amounts(f.parse(campaign, "")) and "kampanya" in f.skip_reasons["aylik"]
    committed = html.replace("Kurulum Yok, Taahhüt Yok", "12 ay taahhüt", 1)
    assert "aylik" not in amounts(SSportPlusFetcher().parse(committed, ""))


def test_google_ai_reads_same_page_by_sku():
    f = GoogleAIFetcher()
    assert amounts(f.parse(fixture("google_one.html"), f.url)) == {"google-ai-plus": "359.99", "google-ai-pro": "869.99"}


def test_google_student_offer_is_watched_without_guessing_a_price():
    def offers(html: str) -> dict[str, str]:
        f = GoogleAIFetcher()
        results = f.parse_pages([(f.url, fixture("google_one.html")), (f.extra_urls[0], html), (f.extra_urls[1], "")])
        assert set(amounts(results)) == {"google-ai-plus", "google-ai-pro"}  # öğrenci fiyatı uydurulmaz
        return getattr(f, "offers", {})

    html = fixture("google_student_offer.html")
    assert offers(html) == {"pro-student": "", "pro-youtube-student": ""}
    assert offers("") == offers("<html>bakım</html>") == {}
    gone = offers(html.replace("YouTube Premium Öğrenci Dahil Google AI Pro paketi edinme", "Başka bir başlık"))
    assert gone["pro-student"] == "" and "artık görünmüyor" in gone["pro-youtube-student"]
    assert "Türkiye'yi bu teklifin dışında" in offers(html.replace("Tunus ve ABD hariç", "Tunus, Türkiye ve ABD hariç"))["pro-student"]
    assert "ülke listesinde Türkiye" in offers(html.replace("Türkiye", "Başka"))["pro-youtube-student"]
    assert "fiyat yazıyor: ₺199,99" in offers(html.replace("(en fazla 4 yıl) aralıksız", "(en fazla 4 yıl) ayda ₺199,99"))["pro-student"]


def test_google_ai_plus_400gb_and_ultra_are_read_from_their_cards():
    def cards(html: str) -> tuple[dict[str, str], GoogleAIFetcher]:
        f = GoogleAIFetcher()
        return amounts(f.parse_optional(f._read_cards, (f.extra_urls[1], html))), f

    html = fixture("google_ai_subscriptions.html")
    ultra = {"google-ai-ultra-5x": "4749.99", "google-ai-ultra-20x": "8999.99"}
    assert cards(html)[0] == {"google-ai-plus-400gb": "199.99"} | ultra
    # Sayfa bazen adın sonuna dipnot numarası koyuyor (arşivdeki kopyalar): yine aynı paket
    footnotes = html.replace(">Google AI Plus</div>", ">Google AI Plus<sup>1</sup></div>").replace(
        ">Google AI Ultra</div>", ">Google AI Ultra<sup>1</sup></div>")
    assert footnotes != html and cards(footnotes)[0] == {"google-ai-plus-400gb": "199.99"} | ultra
    # Aynı kart başka depolamayla yazılırsa hangi Plus olduğu belli değildir: okunmaz
    assert cards(html.replace("400 GB", "1 TB"))[0] == ultra
    # Kampanya yazısı veya ikinci fiyat: tahmin edilmez
    promo, f = cards(html.replace("Ücretsiz plana kıyasla 2 kat", "3 ay boyunca ₺99,99, sonra 2 kat"))
    assert promo == ultra and "kampanya" in f.skip_reasons["google-ai-plus-400gb"]
    changed, f = cards(html.replace("kıyasla 20 kat", "kıyasla 30 kat"))
    assert changed == {"google-ai-plus-400gb": "199.99"} and "ayırt edilemiyor" in f.skip_reasons["google-ai-ultra-20x"]
    broken, f = cards("<html>bakım</html>")
    assert broken == {} and f.extra_urls[1] in f.page_errors


def test_google_student_page_is_stored_without_its_menus():
    f, article = GoogleAIFetcher(), fixture("google_student_offer.html")
    page = f"<html><script>{'x' * 1000}</script><body>{article}</body></html>"
    assert f.trim_page(f.extra_urls[0], page).strip() == article.strip()
    assert f.trim_page(f.url, page) == page and f.trim_page(f.extra_urls[0], "<html>bakım</html>") == "<html>bakım</html>"


def test_google_one_card_must_name_the_plan():
    html = fixture("google_one.html").replace("Google AI Pro", "Google Başka Plan")
    assert "google-ai-pro" not in amounts(GoogleAIFetcher().parse(html, ""))


def claude_pages(store=None, web=None):
    f = ClaudeFetcher()
    store_html, web_html = fixture_pages("claude")
    return f, [(f.urls[0], store if store is not None else store_html), (f.urls[1], web if web is not None else web_html)]


def test_claude_reads_app_store_and_web():
    f, pages = claude_pages()
    results = {r.plan_key: r for r in f.parse_pages(pages)}
    assert (results["pro-app"].amount, results["pro-app"].currency) == (Decimal("999.99"), Currency.TRY)
    assert results["pro-app"].page_url.startswith("https://apps.apple.com/tr/")
    assert (results["pro-web"].amount, results["pro-web"].currency) == (Decimal("20.00"), Currency.USD)
    assert results["pro-web"].page_url == "https://claude.com/pricing"  # yıllık indirimli $17 okunmadı


def test_claude_reads_pro_annual():
    f, pages = claude_pages()
    annual = next(r for r in f.parse_pages(pages) if r.plan_key == "pro-app-yearly")
    assert (annual.amount, annual.currency, annual.period) == (Decimal("11999.99"), Currency.TRY, Period.YEARLY)


def test_claude_reads_max_and_ultra():
    f, pages = claude_pages()
    assert {k: v for k, v in amounts(f.parse_pages(pages)).items() if k in ("max-app", "ultra-app")} == {
        "max-app": "6999.99", "ultra-app": "12999.99"}


def test_claude_ambiguous_or_duplicate_names_are_not_read():
    store_html = fixture_pages("claude")[0]
    # Aynı ürün adı farklı fiyatla iki kez: hangisi doğru bilinmez
    twice = store_html.replace("<span>Claude Pro - Annual</span>", "<span>Claude Pro - Monthly</span>", 1)
    f, pages = claude_pages(store=twice)
    assert "pro-app" not in amounts(f.parse_pages(pages)) and "pro-app" in f.skip_reasons


def test_app_store_helper_requires_turkish_store():
    store_html = fixture_pages("claude")[0]
    assert in_app_purchases(store_html, ClaudeFetcher.url)["Claude Pro - Annual"] == {"₺11.999,99"}
    with pytest.raises(ParseError, match="Türkiye"):
        in_app_purchases(store_html, "https://apps.apple.com/us/app/claude-by-anthropic/id6473753684")


def test_claude_web_price_must_be_monthly_billing():
    web = fixture_pages("claude")[1].replace("</span> if billed monthly", "</span> if billed annually", 1)
    f, pages = claude_pages(web=web)
    assert "pro-web" not in amounts(f.parse_pages(pages)) and "pro-web" in f.skip_reasons


def test_midjourney_reads_monthly_and_yearly_totals():
    f = MidjourneyFetcher()
    results = f.parse(fixture("midjourney.html"), f.url)
    assert amounts(results) == {
        "basic": "10.00", "standard": "30.00", "pro": "60.00", "mega": "120.00",
        "basic-yearly": "96.00", "standard-yearly": "288.00", "pro-yearly": "576.00", "mega-yearly": "1152.00"}
    assert all(r.period == f.spec(r.plan_key).period for r in results)
    assert all(r.currency == Currency.USD for r in results)


def test_midjourney_yearly_total_must_match_monthly_equivalent():
    f = MidjourneyFetcher()
    html = fixture("midjourney.html")
    assert html.count("$96<br>") == 1
    results = amounts(f.parse(html.replace("$96<br>", "$99<br>"), f.url))
    assert "basic-yearly" not in results and results["basic"] == "10.00" and results["pro-yearly"] == "576.00"


def test_midjourney_structure_change_fails():
    with pytest.raises(ParseError, match="0 kez"):
        MidjourneyFetcher().parse(fixture("midjourney.html").replace(">Monthly Price<", ">Price<"), "")


def test_multi_page_fetch_saves_evidence_per_page(tmp_path):
    f = ClaudeFetcher()
    site = FakeSite([(200, html) for html in fixture_pages("claude")])
    report = run_fetcher(f, site.client([]), {}, tmp_path)
    assert report.error is None and len(site.page_requests()) == 2  # her sayfa bir kez
    store, web = (report.evidence_for(u) for u in f.urls)
    assert store != web and store.endswith(".html") and web.endswith("-2.html")
    assert find(tmp_path, store) and find(tmp_path, web)
    assert f.source_type_for(f.urls[0]) == SourceType.APP_STORE and f.source_type_for(f.urls[1]) == SourceType.OFFICIAL_PAGE


def test_multi_page_fails_whole_check_if_one_page_fails(tmp_path):
    site = FakeSite([(200, fixture_pages("claude")[0]), (403, "Access Denied")])
    report = run_fetcher(ClaudeFetcher(), site.client([]), {}, tmp_path)
    assert isinstance(report.error, BlockedError) and report.checks == []  # yarım sonuçla tahmin yok
    local = run_fetcher(ClaudeFetcher(), FakeSite([]).client([]), {}, tmp_path, html="<html></html>")
    assert "tek sayfalı" in str(local.error)


def test_amazon_prime_reads_after_trial_price():
    f = AmazonPrimeFetcher()
    [result] = f.parse(fixture("amazon_prime.html"), f.url)
    assert result.amount == Decimal("99.90") and result.period == Period.MONTHLY
    assert result.raw_snippet == "İlk 30 günden sonra Prime sadece 99,90₺/ay."


def test_amazon_prime_change_and_ambiguity():
    html = fixture("amazon_prime.html")
    assert amounts(AmazonPrimeFetcher().parse(html.replace("sadece 99,90₺/ay", "sadece 119,90₺/ay"), ""))["prime"] == "119.90"
    conflict = html.replace("İstediğin zaman iptal edebilirsin.", "İstediğin zaman iptal edebilirsin. İlk 30 günden sonra Prime sadece 49,90₺/ay.", 1)
    with pytest.raises(ParseError, match="2 farklı"):
        AmazonPrimeFetcher().parse(conflict, "")


STORYTEL_REGULAR = '"price":"329.99","priceCurrency":"TRY","billingDuration":"P1M","priceType":"https://schema.org/RegularPrice"'


def test_storytel_reads_regular_price_not_campaign():
    f = StorytelFetcher()
    [result] = f.parse(fixture("storytel.html"), f.url)
    assert result.amount == Decimal("329.99")  # kampanya (SalePrice ilk 4 ay 164,99) değil
    assert result.raw_snippet == "Unlimited (sku 7777): RegularPrice P1M 329.99 TRY"


def test_storytel_structured_must_match_visible():
    html = fixture("storytel.html")
    assert STORYTEL_REGULAR in html
    changed = html.replace(STORYTEL_REGULAR, STORYTEL_REGULAR.replace("329.99", "349.99"))
    f = StorytelFetcher()
    assert f.parse(changed, "") == [] and "uyuşmuyor" in f.skip_reasons["bireysel"]
    both = changed.replace("₺329.99", "₺349.99")
    assert amounts(StorytelFetcher().parse(both, ""))["bireysel"] == "349.99"


def test_storytel_non_try_is_skipped():
    html = fixture("storytel.html").replace(STORYTEL_REGULAR, STORYTEL_REGULAR.replace('"TRY"', '"EUR"'))
    f = StorytelFetcher()
    assert f.parse(html, "") == [] and "TRY değil" in f.skip_reasons["bireysel"]


def test_x_premium_reads_turkey_web_monthly():
    f = XPremiumFetcher()
    results = f.parse(fixture("x_premium.html"), f.url)
    assert amounts(results) == {"basic": "56.25", "premium": "150.00", "premium-plus": "1450.00"}
    assert results[0].raw_snippet == "Türkiye | Temel Kademe Aylık Fiyatlandırması (Web): 56,25 TRY"
    assert Decimal("598.09") not in {r.amount for r in results}  # yıllık sütun okunmaz


def test_x_premium_requires_single_turkey_row_and_try():
    html = fixture("x_premium.html")
    with pytest.raises(ParseError, match="0 kez"):
        XPremiumFetcher().parse(html.replace(">Türkiye<", ">Turkey<"), "")
    usd = html.replace("150,00 TRY", "150,00 USD", 1)
    assert "premium" not in amounts(XPremiumFetcher().parse(usd, ""))


def test_snapchat_plus_reads_app_store_monthly():
    f = SnapchatPlusFetcher()
    results = f.parse(fixture("snapchat_plus.html"), f.url)
    assert amounts(results) == {"monthly": "47.99", "family": "79.99"}
    result = results[0]
    assert (result.amount, result.currency, result.period) == (Decimal("47.99"), Currency.TRY, Period.MONTHLY)
    assert f.source_type_for(result.page_url) == SourceType.APP_STORE


def test_snapchat_plus_conflicting_prices_are_not_read():
    html = fixture("snapchat_plus.html").replace("₺47,99", "₺82,99", 1)
    f = SnapchatPlusFetcher()
    assert amounts(f.parse(html, f.url)) == {"family": "79.99"} and "monthly" in f.skip_reasons


def test_telegram_premium_reads_monthly_and_yearly():
    f = TelegramPremiumFetcher()
    results = f.parse(fixture("telegram_premium.html"), f.url)
    assert amounts(results) == {"monthly": "189.99", "yearly": "1359.99"}  # haftalık ve Stars okunmaz
    assert {r.plan_key: r.period for r in results} == {"monthly": Period.MONTHLY, "yearly": Period.YEARLY}


@pytest.mark.parametrize("price", ["₺59,99", "₺1.359,99"])
def test_telegram_monthly_requires_plausible_yearly(price):
    # Adında dönem yazmayan ürün, yıllık fiyatla tutarlı değilse aylık sayılmaz
    html = fixture("telegram_premium.html").replace("₺189,99", price)
    f = TelegramPremiumFetcher()
    assert amounts(f.parse(html, f.url)) == {"yearly": "1359.99"} and "monthly" in f.skip_reasons


def test_telegram_monthly_not_read_without_yearly():
    html = fixture("telegram_premium.html").replace("Telegram Premium Annual", "Telegram Premium Other")
    f = TelegramPremiumFetcher()
    assert f.parse(html, f.url) == [] and set(f.skip_reasons) == {"monthly", "yearly"}


@pytest.mark.parametrize(("slug", "expected"), [
    ("chatgpt", {"go": "249.99", "plus": "999.99", "pro-100": "5299.99", "pro-200": "9999.99",
                 "pro-500": "26499.00", "plus-yearly": "9999.99"}),
    ("perplexity", {"pro": "999.99", "pro-yearly": "9999.99"}),
    ("disney-plus", {"reklamsiz-monthly": "449.90", "reklamsiz-yearly": "4499.00"}),
    ("gain", {"monthly": "249.00"}),
    ("notion", {"plus-monthly": "499.99", "plus-yearly": "4999.99", "business-monthly": "1299.99", "business-yearly": "12999.99"}),
    ("dropbox", {"plus-monthly": "79.99", "plus-yearly": "799.99"}),
    ("canva", {"pro-monthly": "239.99", "pro-yearly": "1919.99", "teams-monthly": "239.99", "business-monthly": "339.99", "business-yearly": "3399.99"}),
    ("babbel", {"all-yearly": "3399.00"}),
    ("tod", {"super-lig-monthly": "1989.99", "spor-monthly": "399.00", "spor-yearly": "2499.00"}),
    ("linkedin-premium", {"career-monthly": "109.99", "career-yearly": "659.99"}),
    ("duolingo", {"family-yearly": "1439.99"}),
    ("tv-plus", {"paket-monthly": "299.00", "hbo-monthly": "229.99"}),
    ("fizy", {"student": "34.99"}),
    ("suno", {"pro-monthly": "499.99", "pro-yearly": "4999.99", "premier-monthly": "1499.99", "premier-yearly": "14999.99"}),
    ("character-ai", {"plus-monthly": "499.99", "plus-yearly": "4999.99"}),
    ("poe", {"basic-monthly": "249.99", "basic-yearly": "2499.99", "plus-monthly": "999.99", "plus-yearly": "9999.99"}),
    ("elevenlabs", {"creator-app-yearly": "9999.99"}),
    ("crunchyroll", {"fan-monthly": "69.90", "mega-fan-monthly": "89.90", "mega-fan-yearly": "749.00"}),
    ("d-smart-go", {"film-dizi-monthly": "104.99", "film-dizi-yearly": "749.99", "mega-monthly": "129.99", "mega-yearly": "849.99"}),
    ("muud", {"bireysel-monthly": "49.99", "ogrenci-monthly": "29.99", "duo-monthly": "69.99", "aile-monthly": "99.99",
              "bireysel-yearly": "249.99"}),
    ("lifebox", {"250gb-monthly": "64.99", "2-5tb-monthly": "189.99"}),
    ("zoom", {"pro-monthly": "779.00", "pro-yearly": "7799.99"}),
    ("todoist", {"pro-monthly": "249.99", "pro-yearly": "1999.00"}),
    ("goodnotes", {"essential-yearly": "449.00", "pro-yearly": "1369.99"}),
    ("meta-verified", {"standard-monthly": "259.99"}),
    ("adguard", {"personal-monthly": "149.99", "personal-yearly": "1499.99", "family-monthly": "399.99", "family-yearly": "3499.99"}),
    ("beautyplus", {"pro-monthly": "299.99", "pro-yearly": "999.99"}),
    ("bitdefender", {"mobile-monthly": "149.99", "mobile-yearly": "1499.99", "total-monthly": "449.99", "total-yearly": "4999.99"}),
    ("diyetkolik", {"premium-monthly": "89.99", "premium-yearly": "499.99"}),  # 250 ₺'lik "Discounted" okunmaz
    ("getcontact", {"premium-yearly": "549.00"}),
    ("hevy", {"pro-yearly": "159.99"}),
    ("inshot", {"pro-monthly": "229.99", "pro-yearly": "799.99"}),
    ("meditopia", {"premium-monthly": "359.00", "premium-yearly": "1599.99"}),
    ("picsart", {"pro-monthly": "699.99"}),
    ("vn", {"pro-monthly": "244.99", "pro-yearly": "2000.00"}),
    ("vsco", {"plus-monthly": "87.99", "plus-yearly": "999.99", "pro-monthly": "299.99", "pro-yearly": "1499.99"}),
    ("1password", {"individual-monthly": "229.99", "individual-yearly": "1999.99", "family-monthly": "349.99", "family-yearly": "2999.99"}),
    ("runway", {"standard-monthly": "799.99", "standard-yearly": "7999.99", "pro-monthly": "1999.99"}),
])
def test_app_store_services(slug, expected):
    f = get_fetcher(slug)
    results = f.parse(fixture_pages(slug)[0], f.url)
    assert amounts(results) == expected
    assert all(r.period == f.spec(r.plan_key).period and r.currency == Currency.TRY for r in results)
    assert f.source_type_for(f.url) == SourceType.APP_STORE


@pytest.mark.parametrize("second", ["₺2.499,00", "₺449,90"])  # 5,5 kat: yıllık değil; tek fiyat: dönem belirsiz
def test_app_store_ambiguous_prices_are_not_read(second):
    f = get_fetcher("disney-plus")
    html = fixture_pages("disney-plus")[0].replace("₺4.499,00", second)
    assert f.parse(html, f.url) == []


def read_all(slug: str, *replaced: str | None):
    """Okuyucunun tüm sayfaları; replaced ile sırayla değiştirilen sayfalar (None: kayıtlı hâli)."""
    f = get_fetcher(slug)
    pages = fixture_pages(slug)
    for i, text in enumerate(replaced):
        pages[i] = pages[i] if text is None else text
    return f, f.parse_pages(list(zip(fixture_urls(slug), pages, strict=True)))


def test_exxen_and_spor_share_one_page():
    assert amounts(read_all("exxen")[1]) == {"ads": "275.00", "ad-free": "388.00"}
    assert amounts(read_all("exxen-spor")[1]) == {"sport-ads": "486.00", "sport-ad-free": "599.00"}


@pytest.mark.parametrize(("old", "new"), [
    ("₺113,00", "₺388,00"),  # ek ödeme yerine toplam yazılırsa toplamlar tutmaz
    ("₺211,00", "₺250,00"),
    ("reklamsız pakete geçiş için ek ödeme", "başka bir koşul"),
    ("Exxenspor Aylık Toplam", "Exxenspor Yıllık Toplam"),
])
def test_exxen_inconsistent_page_is_not_read(old, new):
    html = fixture("exxen.html")
    assert old in html
    for slug in ("exxen", "exxen-spor"):
        with pytest.raises(ParseError):
            read_all(slug, html.replace(old, new))


def test_bein_connect_reads_boxless_digiturk_packages():
    assert amounts(read_all("bein-connect")[1]) == {"taraftar": "499.00", "yildiz-dolu": "599.00"}
    html = fixture("bein_connect.html")
    with pytest.raises(ParseError, match="aynı değil"):  # görünen fiyat ile veri farklı
        read_all("bein-connect", html.replace('data-price="499.00"', 'data-price="399.00"'))
    renamed = html.replace("taraftar-paketi-kredi-kartli", "baska-paket")
    assert amounts(read_all("bein-connect", renamed)[1]) == {"yildiz-dolu": "599.00"}


@pytest.mark.parametrize("yearly", ["₺329,99", "₺1.099,99"])  # 3 kat: üç aylık olabilir; 10 kat: %50 indirim değil
def test_linkedin_needs_official_half_price_ratio(yearly):
    with pytest.raises(ParseError):
        read_all("linkedin-premium", fixture("linkedin_app_store.html").replace("₺659,99", yearly))


def test_linkedin_rotating_list():
    f = get_fetcher("linkedin-premium")
    good = fixture("linkedin_app_store.html")
    legacy = good.replace("Premium Career", "Job Seeker Basic subscription").replace("₺109,99", "₺1.299,99")
    expected = {"career-monthly": "109.99", "career-yearly": "659.99"}
    assert amounts(f.parse_pages([(f.urls[0], legacy), (f.urls[1], good)])) == expected
    with pytest.raises(NotListedError):  # eski ürün adları güncel paket sayılmaz
        f.parse_pages([(f.urls[0], legacy), (f.urls[1], legacy)])


def test_canva_pro_current_price_needs_exactly_two():
    html = fixture_pages("canva")[0].replace("₺99,99", "₺239,99", 1)
    f = get_fetcher("canva")
    assert "pro-monthly" not in amounts(f.parse(html, f.url))


def test_xbox_reads_all_plans_from_one_page():
    f, results = read_all("xbox-game-pass")
    assert amounts(results) == {"essential": "269.00", "premium": "409.00", "pc": "419.00", "ultimate": "529.00"}
    html = fixture_pages("xbox-game-pass")[0]
    f, results = read_all("xbox-game-pass", html.replace('"listPrice":529', '"listPrice":99'))  # kampanya
    assert "ultimate" not in amounts(results) and "ultimate" in f.skip_reasons
    _, results = read_all("xbox-game-pass", html.replace('"title":"PC Game Pass"', '"title":"Başka ürün"'))
    assert "pc" not in amounts(results)
    assert amounts(read_all("xbox-game-pass", html.replace('"currency":"TRY"', '"currency":"USD"'))[1]) == {}
    with pytest.raises(ParseError):
        read_all("xbox-game-pass", "<html><body></body></html>")


def test_ea_play_reads_turkish_store_and_pro_usd():
    f, results = read_all("ea-play")
    assert amounts(results) == {"play-monthly": "219.99", "play-yearly": "1499.99",
                                "pro-monthly": "16.99", "pro-yearly": "119.99"}
    assert {c.verdict for c in validate(f, results, {})} == {Verdict.NEW}  # para birimi ve dönem uyuyor
    # Sayfada "/ay" fiyatı küçük tutarla aynı değilse dönem belli değildir
    _, results = read_all("ea-play", fixture_pages("ea-play")[0].replace("219,99 ₺/ay", "319,99 ₺/ay"))
    assert set(amounts(results)) == {"pro-monthly", "pro-yearly"}


def test_tabii_reads_premium_sentence():
    html = fixture_pages("tabii")[0]
    assert amounts(read_all("tabii")[1]) == {"premium": "99.00"}
    assert amounts(read_all("tabii", html.replace("Aylık 99 TL", "Aylık 129,90 TL"))[1]) == {"premium": "129.90"}
    with pytest.raises(ParseError):
        read_all("tabii", html + "Aylık 149 TL ödeyerek tabii Premium")


@pytest.mark.parametrize(("slug", "lira", "dollar"), [
    ("github-copilot", {"app-Pro": "299.99", "app-Pro+": "1799.99", "app-Max": "3999.99"}, {"Pro": "10.00", "Pro+": "39.00", "Max": "100.00"}),
    ("strava", {"app-monthly": "129.99", "app-yearly": "799.99"}, {"monthly": "4.99", "yearly": "29.99"}),
    # Yıllık App Store'da satılmaz; %50 indirimli 119,50 $ okunmaz
    ("coursera-plus", {"app-monthly": "699.99"}, {"monthly": "35.00", "yearly": "239.00"}),
])
def test_dollar_services_also_read_lira_from_app_store(slug, lira, dollar):
    f, results = read_all(slug)
    assert amounts(results) == lira | dollar
    assert all(r.currency == (Currency.TRY if r.plan_key in lira else Currency.USD) == f.spec(r.plan_key).currency for r in results)
    assert all(f.spec(k).channel == Channel.APP_STORE for k in lira)
    # Web sayfası bozulsa da TL fiyat okunur; App Store bozulursa kontrol başarısızdır
    f, results = read_all(slug, None, "<html><body>Pro $10</body></html>")
    assert amounts(results) == lira and f.page_errors
    with pytest.raises(ParseError):
        read_all(slug, "<html><body>Pro 10 ₺</body></html>")


def test_adobe_reads_vat_included_prices_and_links_to_plans_page():
    f, results = read_all("adobe-cc")
    assert amounts(results) == {"photo": "669.00", "cc-pro": "2299.00"}
    assert {f.public_url(r.page_url) for r in results} == {"https://www.adobe.com/tr/creativecloud/plans.html"}
    cards, photo, _ = fixture_pages("adobe-cc")
    # Kart başka teklife geçtiyse, KDV hariçse veya para birimi TL değilse okunmaz
    assert "photo" not in amounts(read_all("adobe-cc", cards.replace("MzCpF9nUi8rEzyW", "BaskaTeklif"))[1])
    assert "photo" not in amounts(read_all("adobe-cc", None, photo.replace("TAX_INCLUSIVE", "TAX_EXCLUSIVE"))[1])
    assert "photo" not in amounts(read_all("adobe-cc", None, photo.replace('"currencyCode":"TRY"', '"currencyCode":"USD"'))[1])
    f, results = read_all("adobe-cc", None, photo.replace('"price":669.0', '"price":399.0,"priceWithoutDiscount":669.0'))
    assert "photo" not in amounts(results) and "kampanya" in f.skip_reasons["photo"]
    with pytest.raises(ParseError):
        read_all("adobe-cc", "<html></html>")


def test_hbomax_contract_gives_yearly_and_campaign_free_monthly():
    f, results = read_all("hbo-max")
    # Reklamlı Temel kartı kampanyalı: kampanyasız fiyat sözleşme sayfasından
    assert amounts(results) == {
        "standart": "259.90", "ozel": "349.90", "reklamli-temel": "199.90",
        "reklamli-temel-yearly": "1918.80", "standart-yearly": "2590.80", "ozel-yearly": "3502.80",
    }
    contract = fixture_pages("hbo-max")[1]
    assert "standart-yearly" not in amounts(read_all("hbo-max", None, contract.replace("2.590,80 TL/yıl", "2.590,80 TL/ay"))[1])


def test_amazon_ad_free_addon():
    _, results = read_all("amazon-prime")
    assert amounts(results) == {"prime": "99.90", "ad-free": "59.90"}
    assert amounts(read_all("amazon-prime", None, "<html><body>Reklamsız Prime Video</body></html>")[1]) == {"prime": "99.90"}


def test_fizy_reads_price_after_free_period():
    f, results = read_all("fizy")
    assert amounts(results) == {"student": "34.99", "web-individual": "69.99", "web-duo": "89.99",
                                "web-family": "114.99", "web-student": "34.99"}
    web = next(r for r in results if r.plan_key == "web-family")
    assert f.public_url(web.page_url) == "https://fizy.com/premium.html"


@pytest.mark.parametrize(("slug", "expected"), [
    ("chatgpt", {"go-web": "6.00", "plus-web": "20.00"}), ("notion", {"plus-web": "12.00", "plus-web-yearly": "120.00", "business-web": "24.00", "business-web-yearly": "240.00"}), ("dropbox", {"plus-web": "11.99"}),
])
def test_web_usd_prices(slug, expected):
    f, results = read_all(slug)
    web = [r for r in results if r.currency == Currency.USD]
    assert amounts(web) == expected
    assert all(r.period == (Period.YEARLY if r.plan_key.endswith("-yearly") else Period.MONTHLY) for r in web)
    # Web sayfası bozulursa App Store fiyatları yine okunur
    _, results = read_all(slug, None, "<html><body>yeni tasarım</body></html>")
    assert results and all(r.currency == Currency.TRY for r in results)


def test_dropbox_web_requires_monthly_and_no_campaign():
    html = fixture_pages("dropbox")[1]
    yearly = html.replace('value="monthly" checked=""', 'value="monthly"').replace('checked="" value="monthly"', 'value="monthly"')
    f, results = read_all("dropbox", None, yearly)
    assert "plus-web" not in amounts(results) and "seçili değil" in str(next(iter(f.page_errors.values())))
    sale = html.replace('<span data-testid="price_test_id">$11.99', '<s data-testid="strikethrough_price_test_id">$14.99</s><span data-testid="price_test_id">$11.99', 1)
    f, results = read_all("dropbox", None, sale)
    assert "plus-web" not in amounts(results) and "kampanya" in f.skip_reasons["plus-web"]


def test_elevenlabs_reads_regular_prices_not_the_offer():
    expected = {"starter-monthly": "6.00", "starter-yearly": "60.00", "creator-monthly": "22.00", "creator-yearly": "220.00",
                "pro-monthly": "99.00", "pro-yearly": "990.00"}
    html = fixture_pages("elevenlabs")[1]
    assert amounts(read_all("elevenlabs")[1]) == expected | {"creator-app-yearly": "9999.99"}
    assert "Then $6 per month" in html
    ended = html.replace("Then $6 per month", "").replace("Then $22 per month", "")  # süreli teklif bitince
    assert amounts(read_all("elevenlabs", None, ended)[1]) == expected | {"creator-app-yearly": "9999.99"}
    f, results = read_all("elevenlabs", None, html.replace("Then $6 per month", "Then $9 per month"))  # tutarsız sayfa
    assert amounts(results) == {"creator-app-yearly": "9999.99"} and f.page_errors


def test_youtube_second_layout_is_read_too():
    f = get_fetcher("youtube-premium")
    report = run_fetcher(f, FakeSite([(200, fixture("youtube_premium_2.html"))]).client([]), {}, Path(mkdtemp()))
    assert {c.spec.key: str(c.result.amount) for c in report.checks if c.result} == {
        "individual": "119.99", "family": "239.99", "student": "79.99", "individual-yearly": "1199.99"}
    assert report.ok  # Lite bu düzende yok: hata değil, "okunmadı" denir


def test_tv_plus_rotating_list():
    f = get_fetcher("tv-plus")
    good = fixture("tv_plus_app_store.html")
    films = good.replace("TV+ Paketi / Monthly", "Film A").replace("TV+ Premium x HBO Max / Monthly", "Film B")
    assert len(f.parse_pages([(f.urls[0], films), (f.urls[1], good)])) == 2
    with pytest.raises(NotListedError):
        f.parse_pages([(f.urls[0], films), (f.urls[1], films)])


def test_youtube_reads_regular_price_not_trial():
    f = get_fetcher("youtube-premium")
    html = fixture_pages("youtube-premium")[0]
    results = f.parse(html, f.url)
    assert amounts(results) == {"lite": "79.99", "individual": "119.99", "family": "239.99", "student": "79.99",
                                "individual-yearly": "1199.99"}
    # Aynı paket sayfada iki farklı fiyatla geçerse hiçbiri kabul edilmez
    checks = {c.spec.key: c.verdict for c in validate(f, f.parse(html.replace("₺239,99", "₺299,99", 1), f.url), {})}
    assert checks["family"] == Verdict.INVALID and checks["lite"] == Verdict.NEW
    with pytest.raises(ParseError):
        f.parse(html.replace("₺", "$"), f.url)


def test_ps_plus_reads_structured_prices():
    f = get_fetcher("ps-plus")
    html = fixture_pages("ps-plus")[0]
    assert amounts(f.parse(html, f.url)) == {
        "essential-monthly": "400.00", "essential-yearly": "2890.00", "extra-monthly": "600.00",
        "extra-yearly": "4810.00", "deluxe-monthly": "710.00", "deluxe-yearly": "5560.00",
    }
    with pytest.raises(ParseError):
        f.parse(html.replace("TRY", "USD"), f.url)
    with pytest.raises(ParseError):
        f.parse("<html><body></body></html>", f.url)


def test_tivibu_reads_monthly_and_skips_discounts():
    f = get_fetcher("tivibu")
    html = fixture_pages("tivibu")[0]
    assert amounts(f.parse(html, f.url)) == {"super": "159.90", "cinema": "139.90"}
    discounted = re.sub(r'(<div class="price">\s*159,90)', r'<div class="oldprice">199,90</div>\1', html)
    f = get_fetcher("tivibu")
    assert amounts(f.parse(discounted, f.url)) == {"cinema": "139.90"} and "super" in f.skip_reasons


def test_registry_and_turkish_urls():
    assert set(FETCHERS) == set(FIXTURE_FOR)
    for slug in FETCHERS:
        fetcher = get_fetcher(slug)
        for url in fetcher.urls:
            # Türkiye sayfası: /tr, tr-tr, hl=tr; sadece Türkiye'de hizmet veren servis; veya global USD sayfası
            assert url.startswith("https://") and (
                re.search(r"/tr(-tr)?(/|$)|[?&]hl=tr\b|[?&]locale=tr_TR\b", url, re.I) or slug in TURKEY_ONLY_SERVICES or url in GLOBAL_USD_PAGES | COUNTRY_CHECKED_PAGES
            ), url
        # Her okuyucu kendi fixture'larını okuyabilmeli (sayfa yapısı değişince burada bozulur)
        pages = fixture_pages(slug)
        results = fetcher.parse_pages(list(zip(fixture_urls(slug), pages, strict=True)))
        assert {r.plan_key for r in results} == {p.key for p in fetcher.plans} and results, slug


@pytest.mark.parametrize(
    ("text", "expected"),
    [("₺329,99/ay", "329.99"), ("1699,99 TL", "1699.99"), ("₺3.299,99", "3299.99"), ("₺115", "115.00"),
     ("1.699 TL", "1699.00"), ("49,99 TL", "49.99")],
)
def test_parse_tr_amount(text, expected):
    assert parse_tr_amount(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["", "ücretsiz", "₺0", "1,999"])
def test_parse_tr_amount_rejects(text):
    with pytest.raises(ParseError):
        parse_tr_amount(text)


# ---------- Ortak doğrulama ----------


def result(key: str, amount: str, currency=Currency.TRY, period=Period.MONTHLY) -> FetchResult:
    return FetchResult(key, Decimal(amount), currency, period, "", "")


def verdicts(results, previous) -> dict[str, Verdict]:
    return {c.spec.key: c.verdict for c in validate(SpotifyFetcher(), results, previous)}


def test_validate_rules():
    previous = {"bireysel": Decimal("100"), "ogrenci": Decimal("100"), "duo": Decimal("100"), "aile": Decimal("100")}
    got = verdicts(
        [result("bireysel", "100.00"), result("ogrenci", "160.00"), result("duo", "160.01"), result("aile", "99.99")],
        previous,
    )
    assert got == {
        "bireysel": Verdict.UNCHANGED,
        "ogrenci": Verdict.CHANGED,  # tam %60 artış: sınırda, şüpheli değil
        "duo": Verdict.SUSPICIOUS,  # %60'tan büyük artış
        "aile": Verdict.SUSPICIOUS,  # herhangi bir düşüş
    }


def test_validate_new_missing_invalid():
    got = verdicts(
        [result("bireysel", "115"), result("ogrenci", "5", currency=Currency.USD),
         result("duo", "159", period=Period.YEARLY)],
        {"bireysel": None},
    )
    assert got == {
        "bireysel": Verdict.NEW,
        "ogrenci": Verdict.INVALID,  # para birimi TRY değil
        "duo": Verdict.INVALID,  # dönem uymuyor
        "aile": Verdict.MISSING,  # sayfada yok: tahmin edilmez
    }


def test_validate_conflicting_duplicates_are_invalid():
    got = verdicts([result("duo", "159"), result("duo", "169"), result("aile", "199"), result("aile", "199")], {})
    assert got["duo"] == Verdict.INVALID
    assert got["aile"] == Verdict.NEW  # aynı tutar iki kez: sorun değil


def test_validate_unknown_plan_key_fails():
    with pytest.raises(ParseError, match="tanımsız paket"):
        validate(SpotifyFetcher(), [result("platinum", "999")], {})


def test_change_pct():
    [check] = [c for c in validate(SpotifyFetcher(), [result("duo", "189")], {"duo": Decimal("159")}) if c.result]
    assert check.change_pct == Decimal("18.9")


# ---------- Sitelere saygı: istekler (sahte sunucu) ----------


class FakeSite:
    """httpx.MockTransport ile sahte site. Sayfa yanıtları sırayla verilir."""

    def __init__(self, page_responses, robots=(200, "User-agent: *\nAllow: /\n")):
        self.page_responses = list(page_responses)
        self.robots = robots
        self.requests: list[httpx.Request] = []
        self.rendered: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/robots.txt":
            status, body = self.robots
            return httpx.Response(status, text=body)
        item = self.page_responses.pop(0)
        if isinstance(item, Exception):
            raise item
        status, body = item
        return httpx.Response(status, text=body)

    def page_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path != "/robots.txt"]

    def client(self, sleeps: list[float]) -> PageClient:
        return PageClient(
            client=httpx.Client(transport=httpx.MockTransport(self.handler)),
            sleep=sleeps.append,
            now=lambda: datetime(2026, 12, 5, 6, 0, tzinfo=UTC),
            render=self.render,
        )

    def render(self, url, headers, ready, allowed) -> httpx.Response:
        """Tarayıcının yerine: aynı yanıt sırasından verir."""
        request = httpx.Request("GET", url, headers=headers)
        response = self.handler(request)
        response.request = request
        self.rendered.append(url)
        return response


URL = "https://ornek-servis.example/tr-tr/fiyatlar"


def test_request_headers_identify_us():
    site, sleeps = FakeSite([(200, "<html>ok</html>")]), []
    site.client(sleeps).get(URL)
    request = site.page_requests()[0]
    assert "ornek.admin@gmail.com" in request.headers["user-agent"] or get_settings().contact_email in request.headers["user-agent"]
    assert request.headers["user-agent"].startswith("PlatformAbonelikleri-FiyatKontrol/1.0")
    assert request.headers["accept-language"].startswith("tr-TR")


def test_requires_contact_email(monkeypatch):
    monkeypatch.setattr(get_settings(), "contact_email", "")
    with pytest.raises(FetchError, match="CONTACT_EMAIL"):
        user_agent()


def test_single_request_when_successful():
    site, sleeps = FakeSite([(200, "<html>ok</html>")]), []
    page = site.client(sleeps).get(URL)
    assert page.status == 200 and len(site.page_requests()) == 1 and sleeps == []


def test_retries_at_most_twice_with_waits():
    site, sleeps = FakeSite([(500, ""), httpx.ConnectTimeout("zaman aşımı"), (200, "<html>ok</html>")]), []
    assert site.client(sleeps).get(URL).text == "<html>ok</html>"
    assert len(site.page_requests()) == 1 + MAX_RETRIES
    assert sleeps == [2.0, 5.0]


def test_gives_up_after_two_retries():
    site, sleeps = FakeSite([(502, ""), (502, ""), (502, ""), (200, "asla istenmemeli")]), []
    with pytest.raises(FetchError, match="2 tekrar"):
        site.client(sleeps).get(URL)
    assert len(site.page_requests()) == 3


def test_same_site_is_not_hit_back_to_back():
    site, sleeps = FakeSite([(200, "<html>1</html>"), (200, "<html>2</html>"), (200, "<html>3</html>")]), []
    client = site.client(sleeps)
    client.get(URL)
    client.get("https://baska-servis.example/tr")  # başka site beklemez
    assert sleeps == []
    client.get(URL + "?2")
    assert [round(s) for s in sleeps] == [HOST_GAP]


def test_slow_down_answer_is_waited_and_tried_once_more():
    """24 Aralık 2026: App Store 429 dedi, üç servis yanlışlıkla elle kontrole düştü."""
    site, sleeps = FakeSite([(429, "yavaş"), (200, "<html>ok</html>")]), []
    assert site.client(sleeps).get(URL).text == "<html>ok</html>" and sleeps == [SLOW_DOWN_WAIT]


def test_site_that_keeps_saying_slow_down_is_left_alone_for_the_run():
    site, sleeps = FakeSite([(429, "yavaş"), (429, "yavaş"), (200, "asla istenmemeli")]), []
    client = site.client(sleeps)
    for url in (URL, URL + "?2"):
        with pytest.raises(RateLimitedError, match="429"):
            client.get(url)
    assert len(site.page_requests()) == 2


@pytest.mark.parametrize("status", [401, 403])
def test_blocked_status_is_never_retried(status):
    site, sleeps = FakeSite([(status, "Access Denied"), (200, "asla istenmemeli")]), []
    with pytest.raises(BlockedError, match="Elle kontrol"):
        site.client(sleeps).get(URL)
    assert len(site.page_requests()) == 1 and sleeps == []


@pytest.mark.parametrize("body", [
    '<html><script src="/cdn-cgi/challenge-platform/h/b/orchestrate"></script></html>',
    "<html><p>Please verify you are a human</p></html>",
    "<html><head><title>Request Rejected</title></head><body>The requested URL was rejected. "
    "Please consult with your administrator.<br><br>Your support ID is: <123></body></html>",
])
def test_challenge_page_is_blocked_not_bypassed(body):
    site, sleeps = FakeSite([(200, body)]), []
    with pytest.raises(BlockedError, match="bot doğrulaması"):
        site.client(sleeps).get(URL)
    assert len(site.page_requests()) == 1


def test_cloudflare_passive_script_is_not_a_block():
    site, sleeps = FakeSite([(200, fixture("exxen.html"))]), []  # normal açılan gerçek sayfa
    assert "challenge-platform" in fixture("exxen.html")
    assert site.client(sleeps).get(URL).status == 200


def test_same_page_is_requested_once_per_client():
    site, sleeps = FakeSite([(200, "ilk"), (200, "asla istenmemeli")]), []
    client = site.client(sleeps)
    assert client.get(URL) is client.get(URL) and len(site.page_requests()) == 1


def test_normal_page_with_recaptcha_form_is_not_blocked():
    site, sleeps = FakeSite([(200, '<html><div class="g-recaptcha"></div>₺159 / ay</html>')]), []
    assert site.client(sleeps).get(URL).status == 200


def test_robots_disallow_prevents_request():
    site, sleeps = FakeSite([(200, "asla istenmemeli")], robots=(200, "User-agent: *\nDisallow: /tr-tr/\n")), []
    with pytest.raises(RobotsDisallowedError):
        site.client(sleeps).get(URL)
    assert site.page_requests() == []


def test_robots_rule_for_our_agent():
    robots = "User-agent: PlatformAbonelikleri\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
    site, sleeps = FakeSite([], robots=(200, robots)), []
    assert not site.client(sleeps).allowed(URL)


def test_missing_robots_allows_and_unreachable_robots_is_temporary():
    site, sleeps = FakeSite([(200, "ok")], robots=(404, "")), []
    assert site.client(sleeps).get(URL).status == 200
    site, sleeps = FakeSite([(200, "ok")], robots=(503, "")), []
    client = site.client(sleeps)
    for _ in range(2):  # ikinci sayfada robots.txt yeniden istenmez
        with pytest.raises(FetchError, match="robots.txt alınamadı") as error:
            client.get(URL)
        assert not isinstance(error.value, RobotsDisallowedError)  # kalıcı yasak değil
    assert len(site.requests) == 1 and site.page_requests() == []


def test_robots_is_fetched_once_per_site():
    site, sleeps = FakeSite([(200, "a"), (200, "b")]), []
    client = site.client(sleeps)
    client.get(URL)
    client.get(URL + "?ikinci")
    assert sum(r.url.path == "/robots.txt" for r in site.requests) == 1


# ---------- Kanıt kopyası ve çalıştırma ----------


def test_evidence_is_saved_with_istanbul_date(tmp_path):
    site, sleeps = FakeSite([(200, "<html>₺159 / ay</html>")]), []
    page = site.client(sleeps).get(URL)  # 06:00 UTC = 09:00 İstanbul
    relative = save_evidence("spotify", page, tmp_path)
    assert relative == "2026-12-05/spotify-090000.html"
    assert [p.name for p in tmp_path.rglob("*.*")] == ["spotify-090000.html.gz"]  # sıkıştırılmış, yarım dosya yok
    saved = read_text(tmp_path, relative)
    assert saved.startswith(f"<!-- kaynak: {URL} | alındı: 2026-12-05T06:00:00+00:00 | HTTP 200 -->")
    assert "₺159 / ay" in saved


def test_run_fetcher_reads_saves_and_validates(tmp_path):
    site, sleeps = FakeSite([(200, fixture("spotify.html"))]), []
    report = run_fetcher(SpotifyFetcher(), site.client(sleeps), {"duo": Decimal("159")}, evidence_dir=tmp_path)
    assert report.ok and report.error is None
    assert report.evidence_path and find(tmp_path, report.evidence_path)
    by_key = {c.spec.key: c.verdict for c in report.checks}
    assert by_key["duo"] == Verdict.UNCHANGED and by_key["bireysel"] == Verdict.NEW


def test_run_fetcher_never_raises_and_never_guesses(tmp_path):
    site, sleeps = FakeSite([(403, "Forbidden")]), []
    report = run_fetcher(SpotifyFetcher(), site.client(sleeps), {}, evidence_dir=tmp_path)
    assert report.error is not None and report.error.kind == "blocked"
    assert report.checks == [] and not report.ok
    assert list(tmp_path.iterdir()) == []  # engellenen sayfa kaydedilmez

    site, sleeps = FakeSite([(200, "<html>yapısı tamamen değişmiş</html>")]), []
    report = run_fetcher(SpotifyFetcher(), site.client(sleeps), {}, evidence_dir=tmp_path)
    assert isinstance(report.error, ParseError) and report.checks == []
    assert report.evidence_path  # okunamayan sayfanın kopyası yine de saklanır (inceleme için)


# ---------- Elle çalıştırma komutu ----------


@pytest.fixture
def command_db(db: Session, connection, monkeypatch):
    run_seed(db, load_seed(DEFAULT_SEED_PATH))
    db.flush()
    monkeypatch.setattr(fetch_prices, "SessionLocal", sessionmaker(bind=connection, join_transaction_mode="create_savepoint"))
    return db


def test_command_with_saved_file(command_db, capsys):
    fixture("icloud_plus.html")  # örnek yoksa atla
    code = fetch_prices.main(["icloud-plus", "--dosya", str(FIXTURES / "icloud_plus.html")])
    out = capsys.readouterr().out
    assert code == 0
    assert "50 GB · Aylık" in out and "49,99 ₺" in out
    assert out.count("aynı") == 5  # seed'deki onaylı fiyatlarla birebir aynı
    assert "Veritabanına bir şey yazılmadı" in out


def test_command_reports_block_and_exit_code(command_db, capsys, tmp_path, monkeypatch):
    monkeypatch.setattr("app.fetchers.base.EVIDENCE_DIR", tmp_path)
    site, sleeps = FakeSite([(403, "Forbidden")]), []
    code = fetch_prices.main(["icloud-plus"], client=site.client(sleeps))
    out = capsys.readouterr().out
    assert code == 1
    assert "ENGELLENDİ" in out and "yayındaki fiyat aynen kalır" in out


def test_command_does_not_write_to_database(command_db, tmp_path, monkeypatch):
    from sqlalchemy import func, select

    from app.models import CheckRun, PricePoint

    monkeypatch.setattr("app.fetchers.base.EVIDENCE_DIR", tmp_path)
    before = command_db.scalar(select(func.count()).select_from(PricePoint))
    site, sleeps = FakeSite([(200, fixture("spotify.html").replace("₺159 / ay", "₺179 / ay"))]), []
    fetch_prices.main(["spotify"], client=site.client(sleeps))
    assert command_db.scalar(select(func.count()).select_from(PricePoint)) == before
    assert command_db.scalar(select(func.count()).select_from(CheckRun)) == 0


def test_command_rejects_unknown_service(command_db, capsys):
    assert fetch_prices.main(["olmayan-servis"]) == 2
    assert "Okuyucusu olmayan servis" in capsys.readouterr().err


# ---------- 23 Aralık 2026'da eklenen servisler (web sayfaları) ----------


@pytest.mark.parametrize(("slug", "currency", "expected"), [
    ("capcut", Currency.TRY, {"pro-monthly": "499.99", "pro-yearly": "2999.99"}),
    # Sayfada ilk görünen 549 / 999 ₺, yıllık paketin aya bölünmüş hâli
    ("geforce-now", Currency.TRY, {"performance-monthly": "599.00", "performance-yearly": "6588.00",
                                   "ultimate-monthly": "1199.00", "ultimate-yearly": "11988.00"}),
    ("ubisoft-plus", Currency.TRY, {"classics-monthly": "199.00", "premium-monthly": "399.00"}),
    ("nba-league-pass", Currency.TRY, {"standard-monthly": "204.99", "premium-monthly": "274.99"}),
    ("uber-one", Currency.TRY, {"monthly": "249.99", "yearly": "2499.90"}),
    ("myfitnesspal", Currency.TRY, {"premium-monthly": "26.99", "premium-yearly": "129.99"}),
    ("grammarly", Currency.USD, {"pro-monthly": "30.00", "pro-yearly": "144.00"}),
])
def test_new_web_services(slug, currency, expected):
    f, results = read_all(slug)
    assert amounts(results) == expected
    assert all(r.currency == currency == f.spec(r.plan_key).currency and r.period == f.spec(r.plan_key).period for r in results)


@pytest.mark.parametrize(("slug", "old", "new", "left"), [
    # Kampanya: normal fiyatla satış fiyatı ayrılınca o paket okunmaz
    ("geforce-now", '"originalPrice":599,', '"originalPrice":699,', {"performance-yearly", "ultimate-monthly", "ultimate-yearly"}),
    ("grammarly", '"regularPriceMoney":{"currency":"USD","value":144.0}', '"regularPriceMoney":{"currency":"USD","value":180.0}', {"pro-monthly"}),
    ("capcut", '"amount":"499.99","cycle":"\\u002Fay"', '"amount":"499.99","cycle":"\\u002Fay","original":"699.99"', {"pro-yearly"}),
    # Fan, Mega Fan aylıktan pahalıysa dönemi belli değildir
    ("crunchyroll", "₺69,90", "₺579,00", {"mega-fan-monthly", "mega-fan-yearly"}),
])
def test_new_services_skip_uncertain_prices(slug, old, new, left):
    html = fixture_pages(slug)[0]
    assert old in html
    f, results = read_all(slug, html.replace(old, new))
    assert set(amounts(results)) == left and f.skip_reasons


@pytest.mark.parametrize(("slug", "old", "new"), [
    ("nba-league-pass", '"currency":"TRY"', '"currency":"USD"'),  # başka ülkenin sayfası
    ("uber-one", "249,99 TL/ay", "299,99 TL/ay"),  # sayfadaki iki fiyat tutmuyor
    ("myfitnesspal", '"try"', '"eur"'),  # TL fiyatı kalkmış
])
def test_new_services_reject_inconsistent_pages(slug, old, new):
    html = fixture_pages(slug)[0]
    assert old in html
    with pytest.raises(ParseError):
        read_all(slug, html.replace(old, new))


@pytest.mark.parametrize("slug", ["capcut", "geforce-now", "ubisoft-plus", "nba-league-pass", "uber-one", "grammarly", "myfitnesspal",
                                  "hepsiburada-premium", "grok"])
def test_new_services_fail_on_changed_page(slug):
    with pytest.raises(ParseError):
        read_all(slug, "<html><body><h1>Yeni sayfa</h1></body></html>")


# ---------- Resmi sayfanın arşiv kopyasından okuma (24 Aralık 2026) ----------


def test_hepsiburada_reads_the_normal_price_not_the_first_month_offer():
    assert amounts(read_all("hepsiburada-premium")[1]) == {"monthly": "69.90", "yearly": "539.00"}  # "ilk ay 1 TL" değil
    html = fixture_pages("hepsiburada-premium")[0]
    for old, new in (('"isAnnual": true', '"isAnnual": false'), ('"monthlyBasePriceText": "69,90 TL"', '"monthlyBasePriceText": "79,90 TL"')):
        assert old in html
        with pytest.raises(ParseError):
            read_all("hepsiburada-premium", html.replace(old, new))


def test_archived_page_is_read_without_touching_the_closed_site(tmp_path):
    site, sleeps = FakeSite(fixture_responses("hepsiburada-premium")), []
    report = run_fetcher(get_fetcher("hepsiburada-premium"), site.client(sleeps), {}, tmp_path)
    assert report.ok and {r.url.host for r in site.requests} == {"web.archive.org"}  # hepsiburada.com hiç istenmedi
    assert [round(s) for s in sleeps] == [4]  # arşive arka arkaya istek atılmaz
    [(url, taken)] = report.copy_times.items()
    assert url == f"https://web.archive.org/web/{COPY_STAMP}/https://www.hepsiburada.com/premium"
    assert taken == datetime(2026, 11, 30, 12, 0, tzinfo=UTC) and find(tmp_path, report.evidence_for(url))


@pytest.mark.parametrize(("responses", "error"), [
    ([(429, "yavaş")] * 2, CopyUnavailableError),
    ([(200, "[]")], CopyUnavailableError),
    ([(200, "<html>bakım</html>")], CopyUnavailableError),
    ([copy_list("https://www.hepsiburada.com/premium", "20260901000000")], FetchError),  # 60 günden eski kopya
])
def test_missing_or_old_copy_is_not_used(tmp_path, responses, error):
    report = run_fetcher(get_fetcher("hepsiburada-premium"), FakeSite(responses).client([]), {}, tmp_path)
    assert type(report.error) is error and not report.checks


# ---------- JavaScript ile yüklenen sayfalar (tarayıcı, 24 Aralık 2026) ----------


def test_grok_reads_monthly_and_yearly_prices():
    f, results = read_all("grok")
    assert amounts(results) == {
        "Plus-monthly": "379.99", "Plus-yearly": "3799.90", "Premium-monthly": "1749.99", "Premium-yearly": "17499.90",
        "Super-monthly": "5899.99", "Super-yearly": "58999.90", "Ultra-monthly": "11499.99", "Ultra-yearly": "114999.90",
    }  # Premium'da 1 haftalık 59,99 ₺ tanıtım fiyatı okunmaz


@pytest.mark.parametrize(("old", "new", "unread"), [
    ("sonra ayda", "ilk 3 ay", "Premium-monthly"),  # tanınmayan tanıtım cümlesi
    ("₺3.799,90/yıl", "₺9.799,90/yıl", "Plus-yearly"),  # aylıkla tutmayan yıllık
    ("₺114.999,90/yıl", "₺61.999,90/yıl", "Super-yearly"),  # gizli blokta aylıkla tutan iki yıllık: hangisi belli değil
])
def test_grok_leaves_unclear_prices_out(old, new, unread):
    html = fixture_pages("grok")[0]
    assert old in html
    assert unread not in amounts(read_all("grok", html.replace(old, new))[1])


def test_grok_rejects_renamed_plans():
    with pytest.raises(ParseError, match="beklenenden farklı"):
        read_all("grok", fixture_pages("grok")[0].replace(">Super<", ">Mega<"))


def test_disney_web_prices_come_from_the_official_help_page():
    f, results = read_all("disney-plus")
    assert amounts(results) == {
        "reklamsiz-monthly": "449.90", "reklamsiz-yearly": "4499.00", "reklamli-web-monthly": "249.90",
        "reklamli-web-yearly": "2499.00", "reklamsiz-web-monthly": "449.90", "reklamsiz-web-yearly": "4499.00",
    }  # "Ekstra Üye" ücreti paket değildir
    assert not any("www.disneyplus.com" in url for url in f.urls)  # robots.txt ile kapalı site hiç istenmez


def test_disney_prices_that_start_later_are_not_read_yet(monkeypatch):
    html = fixture_pages("disney-plus")[1]
    assert "12 Şubat 2026" in html
    later = html.replace("12 Şubat 2026", "15 Ocak 2027").replace("249,90", "299,90")
    monkeypatch.setattr("app.fetchers.disney_plus.today_istanbul", lambda: date(2026, 12, 24))
    f, results = read_all("disney-plus", None, later)
    assert set(amounts(results)) == {"reklamsiz-monthly", "reklamsiz-yearly"} and "15 Ocak 2027" in f.skip_reasons["reklamli-web-monthly"]
    monkeypatch.setattr("app.fetchers.disney_plus.today_istanbul", lambda: date(2027, 1, 15))
    assert amounts(read_all("disney-plus", None, later)[1])["reklamli-web-monthly"] == "299.90"


@pytest.mark.parametrize("day", ["yakında", "12 Subat 2026", "32 Ocak 2026"])
def test_disney_prices_without_a_clear_start_day_are_not_read(day):
    f, results = read_all("disney-plus", None, fixture_pages("disney-plus")[1].replace("12 Şubat 2026", day))
    assert set(amounts(results)) == {"reklamsiz-monthly", "reklamsiz-yearly"} and f.page_errors


def test_pages_that_need_javascript_are_opened_in_the_browser(tmp_path):
    site = FakeSite(fixture_responses("disney-plus"))
    report = run_fetcher(get_fetcher("disney-plus"), site.client([]), {}, tmp_path)
    assert report.ok and site.rendered == ["https://help.disneyplus.com/tr/article/disneyplus-tr-tr-price"]
    for slug in FETCHERS:
        assert set(get_fetcher(slug).rendered) <= set(get_fetcher(slug).urls), slug


def test_help_page_failure_does_not_stop_app_store_prices(tmp_path):
    site = FakeSite([(200, fixture("disney_plus_app_store.html")), (404, "yok")])
    report = run_fetcher(get_fetcher("disney-plus"), site.client([]), {}, tmp_path)
    assert {c.spec.key for c in report.checks if c.result} == {"reklamsiz-monthly", "reklamsiz-yearly"} and not report.ok


def test_browser_follows_robots_and_blocks():
    closed = FakeSite([], robots=(200, "User-agent: *\nDisallow: /plans\n"))
    with pytest.raises(RobotsDisallowedError):
        closed.client([]).get("https://grok.com/plans", re.compile("₺"))
    assert closed.rendered == []
    blocked = FakeSite([(403, "Access Denied")])
    with pytest.raises(BlockedError):
        blocked.client([]).get("https://grok.com/plans", re.compile("₺"))
    assert len(blocked.rendered) == 1  # ısrar edilmez


def test_only_requests_of_the_same_site_are_loaded():
    page = "https://grok.com/plans"
    assert same_site("https://cdn.grok.com/a.js", page) and same_site("https://grok.com/api", page)
    assert not any(same_site(u, page) for u in ("https://www.google-analytics.com/", "https://notgrok.com/", "https://grok.com.kotu.example/"))


def test_endless_or_giant_page_does_not_hang_the_check(monkeypatch):
    monkeypatch.setattr("app.fetchers.base.MAX_PAGE_BYTES", 1000)
    site = FakeSite([(200, "x" * 5000)])
    with pytest.raises(FetchError, match="çok büyük"):
        site.client([]).get(URL)
    monkeypatch.setattr("app.fetchers.base.MAX_PAGE_SECONDS", -1.0)
    site = FakeSite([(200, "yavaş")] * 3)
    with pytest.raises(FetchError):
        site.client([]).get(URL)


def test_browser_sandbox_is_on():
    """Dış siteler açılırken Chrome'un kendi koruması kapatılmaz (Playwright varsayılanı: kapalı)."""
    assert get_settings().browser_sandbox is True


def test_headers_with_turkish_letters_do_not_break_the_read():
    """grok.com böyle bir başlık gönderiyor; kopyalanırken okuma çöküyordu (25 Aralık 2026)."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, content="ücret ₺".encode(), headers=[
            (b"content-type", b"text/html; charset=utf-8"), (b"x-yer", "İstanbul".encode()), (b"set-cookie", b"a=1"), (b"set-cookie", b"b=2")])

    client = PageClient(client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda _: None)
    assert client.get(URL).text == "ücret ₺"


# ---------- App Store'un Türkçe görünümü (ikinci bakış) ----------


def look(slug: str, *pages: str, previous=None, tmp_path) -> tuple[dict[str, str], list[str], object]:
    site = FakeSite([(200, p) if isinstance(p, str) else p for p in pages])
    report = run_fetcher(get_fetcher(slug), site.client([]), previous or {}, tmp_path)
    read = {c.spec.key: str(c.result.amount) for c in report.checks if c.result}
    return read, [str(r.url) for r in site.page_requests()], report


def test_package_missing_from_the_list_is_read_from_the_turkish_view(tmp_path):
    """30 Aralık 2026 20:00: Apple InShot, VSCO ve fizy paketlerini üç bakışta da listelemedi."""
    read, asked, report = look("inshot", fixture("inshot_rotated.html"), fixture("inshot_turkish.html"), tmp_path=tmp_path)
    assert read == {"pro-monthly": "229.99", "pro-yearly": "799.99"} and report.ok
    assert asked == [get_fetcher("inshot").url, "https://apps.apple.com/tr/app/inshot-ai-video-editor/id997362197?l=tr"]
    assert all(c.result.page_url.endswith("?l=tr") and "Türkçe sayfa" in c.result.raw_snippet for c in report.checks)
    assert report.evidence_for(asked[1]) != report.evidence_path  # ikinci sayfanın kanıtı ayrı saklanır

    read, asked, _ = look("fizy", fixture("fizy_rotated.html"), fixture("fizy_texts.json"), fixture("fizy_turkish.html"), tmp_path=tmp_path)
    assert read["student"] == "34.99" and len(read) == 5 and len(asked) == 3


def test_turkish_view_is_not_opened_when_everything_is_read(tmp_path):
    read, asked, _ = look("inshot", fixture("inshot_app_store.html"), tmp_path=tmp_path)
    assert len(read) == 2 and len(asked) == 1


def test_package_missing_from_both_views_stays_unread(tmp_path):
    read, asked, report = look("inshot", fixture("inshot_rotated.html"), fixture("inshot_rotated.html"), tmp_path=tmp_path)
    assert read == {} and isinstance(report.error, NotListedError) and len(asked) == 2
    read, _, report = look("inshot", fixture("inshot_rotated.html"), (404, "yok"), tmp_path=tmp_path)
    assert read == {} and isinstance(report.error, NotListedError)


def test_old_prices_in_the_first_list_do_not_hide_a_clear_second_list(tmp_path):
    """28 Aralık 2026: Perplexity Pro aynı adla beş fiyatla listelendi; hangisinin güncel olduğu belli değildi."""
    mixed, clear = fixture("perplexity_mixed.html"), fixture("perplexity_turkish.html")
    assert look("perplexity", mixed, clear, tmp_path=tmp_path)[0] == {"pro": "999.99", "pro-yearly": "9999.99"}
    assert look("perplexity", mixed, mixed, tmp_path=tmp_path)[0] == {}  # tahmin edilmez


def test_two_views_with_different_prices_are_not_settled_by_the_third(tmp_path):
    iphone, ipad = fixture("duolingo_app_store.html"), fixture("duolingo_ipad.html").replace("₺1.439,99", "₺1.799,99")
    read, asked, report = look("duolingo", iphone, ipad, iphone, tmp_path=tmp_path)
    assert read == {} and "farklı" in str(report.error) and len(asked) == 3
    rotated = fixture("duolingo_rotated.html")
    assert look("duolingo", rotated, rotated, iphone, tmp_path=tmp_path)[0] == {"family-yearly": "1439.99"}


@pytest.mark.parametrize("slug", ["canva", "diyetkolik", "fizy", "goodnotes", "inshot", "todoist", "tv-plus", "vsco", "zoom"])
def test_turkish_names_give_the_same_prices(slug):
    f = get_fetcher(slug)
    keys = {p.key for p in f.plans if p.channel == Channel.APP_STORE}
    page = fixture(f"{slug.replace('-', '_')}_turkish.html")
    results = f.parse_other_view([(f"{f.url.split('?')[0]}?l=tr", page)], keys, strict=False)
    assert {r.plan_key for r in results} == keys
    assert set(f.turkish_names.values()) <= {p.name for p in f.products.values()}
