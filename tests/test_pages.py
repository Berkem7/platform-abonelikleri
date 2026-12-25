"""Kategori ve servis detay sayfaları."""

import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.main import app
from app.models import Announcement, CheckRun, Service
from app.models.enums import AnnouncementStatus, CheckResult, CheckTrigger, Period, PriceStatus
from tests.seeding import seed_with_dates
from tests.factories import add_price, make_category, make_plan, make_service

TODAY = date(2026, 12, 5)


@pytest.fixture
def client(db: Session, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr("app.routers.public.today_istanbul", lambda: TODAY)
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def seeded(db: Session) -> Session:
    seed_with_dates(db)
    db.flush()
    return db


def title_of(html: str) -> str:
    return re.search(r"<title>(.*?)</title>", html, re.S).group(1)


def chart_data(html: str) -> dict:
    return json.loads(re.search(r'<script type="application/json" id="chart-data">(.*?)</script>', html, re.S).group(1))


def service_panel(html: str, slug: str) -> str:
    """Kategori sayfasında tek servisin kutusu."""
    [panel] = [p for p in re.findall(r'<section class="service-panel.*?</section>', html, re.S) if f'id="servis-{slug}"' in p]
    return panel


# ---------- Kategori sayfası ----------


def test_category_page_lists_plans(client: TestClient, seeded: Session):
    res = client.get("/kategori/bulut-depolama")
    assert res.status_code == 200
    html = res.text
    assert title_of(html) == "Bulut Depolama abonelik fiyatları — Platform Abonelikleri"
    for name in ("iCloud+", "Google One", "Dropbox"):
        assert name in html
    assert "1.699,99 ₺" in html  # iCloud+ 6 TB (onaylı)
    assert "84,99" not in html  # Google One Basic (onay bekliyor)
    assert "veri bekleniyor" in html
    assert 'aria-current="page">Bulut Depolama' in html.replace("\n", "").replace("  ", "")


def test_category_includes_services_from_extra_categories(client: TestClient, seeded: Session):
    html = client.get("/kategori/dizi-film").text
    assert "Amazon Prime" in html
    assert "13 servis" in html


def test_category_lists_services_without_plans(client: TestClient, seeded: Session):
    html = client.get("/kategori/dizi-film").text
    panel = service_panel(html, "apple-tv-plus")
    assert "Paket bilgisi bekleniyor" in panel
    assert "veri bekleniyor" in panel and " paket</span>" not in panel
    # Kanal filtresi seçiliyken paketi olmayan servis gösterilmez
    web = client.get("/kategori/dizi-film", params={"kanal": "web"}).text
    assert "Apple TV+" not in web and 'id="servis-netflix"' in web


def test_service_without_plans_page(client: TestClient, seeded: Session):
    empty = seeded.scalars(select(Service).where(Service.slug == "apple-tv-plus")).one()
    empty.official_url = None  # resmi adresi olmayan servis
    seeded.flush()
    html = client.get("/apple-tv-plus").text
    assert "Bu servis için tanımlı paket yok." in html
    assert "henüz onaylı fiyat geçmişi yok" in html
    assert "Resmi sayfa" not in html  # resmi adres yoksa link gösterilmez
    assert "doğrulanmadı" not in html  # servis notu sitede gösterilmez


def test_category_channel_filter(client: TestClient, seeded: Session):
    all_rows = client.get("/kategori/yapay-zeka").text
    app_store = client.get("/kategori/yapay-zeka", params={"kanal": "app-store"}).text
    assert "Midjourney" in all_rows  # sadece web paketleri var
    assert "Midjourney" not in app_store
    assert "ChatGPT" in app_store and "Claude" in app_store
    assert len(re.findall(r'class="channel-tag">.*?</svg>App Store<', app_store)) == app_store.count('<a class="plan-tile') > 0


def test_category_shows_each_service_in_its_own_box(client: TestClient, seeded: Session):
    html = client.get("/kategori/dizi-film").text
    netflix = service_panel(html, "netflix")
    assert netflix.count('<a class="plan-tile') == 3 and "plans-3" in netflix and "3 paket" in netflix
    assert "Amazon Prime" not in netflix and "Disney+" not in netflix  # başka servisin paketi karışmaz
    for text in ("Temel", "Standart", "Premium", "En son fiyat tarihi", "Aylık", 'href="/netflix"'):
        assert text in netflix, text
    assert "<table" not in html


def test_every_category_has_an_icon(client: TestClient, seeded: Session):
    html = client.get("/").text
    sidebar = html[html.index('class="category-list"') : html.index("</aside>")]
    links = sidebar.count('<a class="category-link')
    assert links == sidebar.count('<span class="cat-icon') == sidebar.count("<svg") > 10


def test_new_category_without_icon_shows_a_dot(client: TestClient, db: Session):
    make_category(db, "Yepyeni")
    db.flush()
    html = client.get("/").text
    link = html[: html.index('<span class="category-name">Yepyeni')].rsplit("<a ", 1)[1]
    assert 'class="dot"' in link and "<svg" not in link


def test_category_invalid_channel_shows_all(client: TestClient, seeded: Session):
    html = client.get("/kategori/yapay-zeka", params={"kanal": "<b>yanlis"}).text
    assert "Midjourney" in html and "ChatGPT" in html
    assert "<b>yanlis" not in html


def test_category_empty_channel_message(client: TestClient, seeded: Session):
    html = client.get("/kategori/muzik", params={"kanal": "google-play"}).text
    assert "Bu kanalda paket yok." in html


def test_unknown_category_is_404(client: TestClient, seeded: Session):
    res = client.get("/kategori/yok-boyle")
    assert res.status_code == 404
    assert "Sayfa bulunamadı" in res.text


# ---------- Servis sayfası ----------


def test_service_page_seo(client: TestClient, seeded: Session):
    html = client.get("/icloud-plus").text
    assert title_of(html) == "iCloud+ Üyelik Ücreti Aralık 2026 — Güncel TL Fiyatları"
    assert (
        'content="iCloud+ güncel Türkiye fiyatları: 50 GB paketi 49,99 ₺/ay. '
        'En son fiyat tarihi: 29 Eyl 2026. Tüm paketler, fiyat geçmişi ve zamlar."' in html
    )
    assert '<link rel="canonical" href="http://localhost:8000/icloud-plus">' in html


def test_service_without_prices(client: TestClient, seeded: Session):
    html = client.get("/netflix").text
    assert title_of(html) == "Netflix Üyelik Ücreti Aralık 2026 — Güncel TL Fiyatları"
    assert "doğrulanmış fiyat bekleniyor" in html
    assert "veri bekleniyor" in html
    for pending in ("259,99", "389,99", "499,99"):
        assert pending not in html
    assert "henüz onaylı fiyat geçmişi yok" in html
    assert 'id="chart-data"' not in html
    assert "chart.umd.min.js" not in html  # grafik yoksa kütüphane de yüklenmez


def test_service_notes_are_never_shown(client: TestClient, seeded: Session):
    # Notlar ikincil kaynak bilgisi içerir: sadece admin panelinde
    assert "DonanımHaber" not in client.get("/netflix").text
    assert "OpenTheRank" not in client.get("/chatgpt").text
    assert "JSON-LD" not in client.get("/microsoft-365").text


def test_usd_note_only_for_usd_services(client: TestClient, seeded: Session):
    assert "kura göre değişir" in client.get("/chatgpt").text
    assert "kura göre değişir" not in client.get("/spotify").text


def test_manual_check_and_moved_service(client: TestClient, db: Session, seeded: Session):
    assert client.get("/x-premium").status_code == 200
    db.scalars(select(Service).where(Service.slug == "x-premium")).one().is_active = False
    grok = db.scalars(select(Service).where(Service.slug == "grok")).one()
    assert "henüz yapılmadı" in client.get("/grok").text
    add_price(db, grok.plans[0], "379.99", date(2026, 1, 1))
    db.flush()
    page = client.get("/x-premium", follow_redirects=False)
    assert page.status_code == 301 and page.headers["location"] == "/grok"
    html = client.get("/grok").text
    assert "elle bakıldı" in html and "henüz yapılmadı" not in html


def test_tax_note_and_social_category_for_grok(client: TestClient, seeded: Session):
    assert "vergi hariç" in client.get("/grok").text and "vergi hariç" not in client.get("/suno").text
    assert "Grok (X Premium)" in client.get("/kategori/sosyal").text and "Grok (X Premium)" in client.get("/kategori/yapay-zeka").text


def test_previous_price_increase_and_source(client: TestClient, db: Session):
    service = make_service(db, "Örnek TV", slug="ornek-tv")
    plan = make_plan(db, service, "Standart")
    add_price(db, plan, "189.99", date(2025, 6, 1))
    add_price(db, plan, "259.99", date(2026, 11, 1))
    add_price(db, plan, "399.99", date(2026, 11, 20), status=PriceStatus.PENDING)

    html = client.get("/ornek-tv").text
    row = html[html.index('<li class="offer-cell">'):]
    row = row[: row.index("</li>")]
    assert "259,99 ₺" in row
    assert "189,99 ₺" in row  # önceki fiyat
    assert "+%36,8" in row  # (259.99 - 189.99) / 189.99
    assert "1 Kas 2026" in row
    assert 'href="https://example.com/tr"' in row and 'rel="nofollow noopener noreferrer"' in row
    assert "399,99" not in html


def test_chart_data_contains_only_approved_prices(client: TestClient, db: Session):
    service = make_service(db, "Grafik", slug="grafik-servis")
    plan = make_plan(db, service, "Bireysel")
    add_price(db, plan, "100.00", date(2025, 1, 1))
    add_price(db, plan, "120.00", date(2026, 3, 1))
    add_price(db, plan, "500.00", date(2026, 4, 1), status=PriceStatus.PENDING)
    add_price(db, plan, "600.00", date(2026, 5, 1), status=PriceStatus.REJECTED)
    add_price(db, plan, "130.00", date(2027, 1, 1))  # ileri tarihli

    html = client.get("/grafik-servis").text
    data = chart_data(html)
    assert data["selected"] == plan.id
    [series] = data["series"]
    assert series["label"] == "Bireysel · Aylık"
    assert [(p["d"], p["v"]) for p in series["points"]] == [
        ("2025-01-01", "100.00"),
        ("2026-03-01", "120.00"),
        ("2026-12-05", "120.00"),  # son fiyat bugüne uzatılır
    ]
    assert series["points"][1]["t"] == "120,00 ₺"
    assert "chart.umd.min.js" in html and "service-chart.js" in html


def test_chart_json_is_escaped(client: TestClient, db: Session):
    service = make_service(db, "Kaçış", slug="kacis")
    plan = make_plan(db, service, "</script><script>alert(1)</script>")
    add_price(db, plan, "10.00", date(2026, 1, 1))

    html = client.get("/kacis").text
    block = re.search(r'id="chart-data">(.*?)</script>', html, re.S).group(1)
    assert "<script>" not in block
    assert chart_data(html)["series"][0]["label"].startswith("</script>")


def test_info_boxes(client: TestClient, db: Session):
    service = make_service(db, "Kutu", slug="kutu")
    old = make_plan(db, service, "Eski fiyatlı")
    new = make_plan(db, service, "Yeni fiyatlı", period=Period.YEARLY)
    add_price(db, old, "50.00", date(2026, 2, 1))
    add_price(db, new, "900.00", date(2026, 10, 15))
    finished = datetime(2026, 12, 5, 6, 0, tzinfo=UTC)
    db.add(CheckRun(service=service, started_at=finished - timedelta(seconds=2), finished_at=finished,
                    trigger=CheckTrigger.SCHEDULE, result=CheckResult.UNCHANGED))
    db.flush()

    html = client.get("/kutu").text
    assert "15 Eki 2026" in html  # servis genelinde en son değişim
    assert "5 Aralık" in html and "09:00" not in html  # son kontrol: sadece tarih


def test_announcement_box(client: TestClient, db: Session):
    service = make_service(db, "Duyuru", slug="duyuru-servis")
    plan = make_plan(db, service, "Bireysel")
    add_price(db, plan, "100.00", date(2026, 1, 1))
    db.add_all([
        Announcement(plan=plan, new_amount=Decimal("129.99"), effective_date=date(2027, 1, 1),
                     source_url="https://example.com/duyuru", status=AnnouncementStatus.ANNOUNCED),
        Announcement(plan=plan, new_amount=Decimal("777.77"), effective_date=date(2026, 11, 1),
                     source_url="https://example.com/eski", status=AnnouncementStatus.ANNOUNCED),
        Announcement(plan=plan, new_amount=Decimal("888.88"), effective_date=date(2027, 2, 1),
                     source_url="https://example.com/iptal", status=AnnouncementStatus.CANCELLED),
    ])
    db.flush()

    html = client.get("/duyuru-servis").text
    assert "Duyurulan zam" in html
    assert "129,99 ₺" in html and "1 Oca 2027" in html
    assert "777,77" not in html  # tarihi geçmiş
    assert "888,88" not in html  # iptal edilmiş


def test_no_announcement_box_by_default(client: TestClient, seeded: Session):
    assert "Duyurulan zam" not in client.get("/icloud-plus").text


def test_action_links(client: TestClient, seeded: Session):
    html = client.get("/spotify").text
    assert 'href="/alarm?servis=spotify"' in html
    assert 'href="/bildir?servis=spotify"' in html
    assert 'href="https://www.spotify.com/tr/premium/" target="_blank" rel="nofollow noopener noreferrer"' in html


def test_links_are_paths_not_absolute_urls(client: TestClient, seeded: Session):
    html = client.get("/icloud-plus", headers={"host": "127.0.0.1:9999"}).text
    assert "127.0.0.1" not in html
    assert 'href="/kategori/bulut-depolama"' in html


@pytest.mark.parametrize("path", ["/yok-boyle", "/alarm/yok/abc", "/Netflix", "/netflix.php", "/yonetim-yok"])
def test_unknown_or_reserved_paths_are_404(client: TestClient, seeded: Session, path: str):
    res = client.get(path)
    assert res.status_code == 404
    assert "Sayfa bulunamadı" in res.text
    assert 'content="noindex"' in res.text
    assert "Traceback" not in res.text


def test_changed_css_gets_new_address(client: TestClient, seeded: Session):
    """Tarayıcı güncellemeden sonra eski stil dosyasını kullanmasın (gizli bot alanı görünür kalıyordu)."""
    [address] = re.findall(r'href="(/static/css/site\.css\?v=[0-9a-f]+)"', client.get("/").text)
    assert client.get(address).status_code == 200


def test_inactive_service_is_404(client: TestClient, seeded: Session):
    service = seeded.scalars(select(Service).where(Service.slug == "spotify")).one()
    service.is_active = False
    seeded.flush()
    assert client.get("/spotify").status_code == 404
    assert "Spotify" not in client.get("/kategori/muzik").text


def test_service_name_is_escaped(client: TestClient, db: Session):
    category = make_category(db)
    make_service(db, "<script>alert(1)</script>", category=category, slug="xss", initials="<i>")
    html = client.get("/xss").text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_static_404_stays_plain(client: TestClient):
    res = client.get("/static/yok.css")
    assert res.status_code == 404
    assert "Sayfa bulunamadı" not in res.text


def test_chart_vendor_file_is_served(client: TestClient):
    res = client.get("/static/vendor/chart.js/chart.umd.min.js")
    assert res.status_code == 200
    assert "Chart.js v4.6.2" in res.text[:200]


def test_monthly_and_yearly_are_shown_as_separate_tags(client, db):  # noqa: F811
    s = make_service(db, "Etiketli", slug="etiketli")
    add_price(db, make_plan(db, s, name="Kisa"), "100.00", date(2026, 1, 1))
    add_price(db, make_plan(db, s, name="Uzun", period=Period.YEARLY), "1000.00", date(2026, 1, 1))
    db.commit()
    for path in ("/etiketli", f"/kategori/{s.category.slug}", "/aboneliklerim"):
        html = client.get(path).text
        assert 'class="period period-monthly"' in html and 'class="period period-yearly"' in html, path
        assert html.count("</svg>Aylık</span>") and html.count("</svg>Yıllık</span>"), path
    assert 'class="period period-monthly"' in client.get("/").text
