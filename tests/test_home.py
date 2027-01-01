"""Ana sayfa: sadece onaylı fiyatlar, "—" gösterimi, sıralama, tema ve güvenlik."""

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import get_db
from app.main import app
from app.models import CheckRun
from app.models.enums import CheckResult, CheckTrigger
from app.templating import format_check_day
from scripts.seed import DEFAULT_SEED_PATH, load_seed, run_seed
from tests.factories import add_price, make_plan, make_service

FOOTER = "Fiyatlar servislerin resmi sayfalarından alınır. Ödeme yapmadan önce güncel fiyatı resmi sitede kontrol edin."


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def seeded(db: Session) -> Session:
    run_seed(db, load_seed(DEFAULT_SEED_PATH))
    db.flush()
    return db


def test_home_shows_only_approved_prices(client: TestClient, seeded: Session):
    html = client.get("/").text

    # Onaylı: iCloud+ 50 GB ve Microsoft 365 Temel (aylık en ucuzlar)
    assert "49,99 ₺" in html
    assert "76,99 ₺" in html
    # Onay bekleyen fiyatlar sayfada hiç geçmemeli
    for pending in ("259,99", "389,99", "115,00", "999,99", "869,99"):
        assert pending not in html, pending


def test_services_without_approved_price_show_dash(client: TestClient, seeded: Session):
    html = client.get("/").text
    assert "veri bekleniyor" in html
    assert html.count("veri bekleniyor") == 83  # 85 servisten sadece 2'sinin onaylı fiyatı var
    assert '<span class="price price-missing">—</span>' in html


def test_layout_parts(client: TestClient, seeded: Session):
    res = client.get("/")
    assert res.status_code == 200
    assert res.headers["content-type"] == "text/html; charset=utf-8"
    html = res.text
    assert FOOTER in html
    assert "En son zam alanlar" in html
    assert "Henüz onaylı zam kaydı yok." in html
    assert "Son kontrol: henüz yapılmadı" in html
    assert 'href="/kategori/dizi-film"' in html
    assert "Bulut Depolama" in html
    # Tema: CSS'ten önce çalışan script ve buton
    assert html.index("js/theme-init.js") < html.index("css/site.css")
    assert 'id="theme-toggle"' in html
    # Tema butonu sadece simge: görünür yazı yok, adı aria-label/title'da
    button = html[html.index('id="theme-toggle"') : html.index("</button>", html.index('id="theme-toggle"'))]
    assert 'aria-label="Koyu temaya geç"' in button and 'title="Koyu temaya geç"' in button
    assert "Koyu tema<" not in button and "theme-toggle-text" not in button
    # Google Fonts gibi dış kaynak yok
    assert "fonts.googleapis.com" not in html
    assert "fonts.gstatic.com" not in html


def test_category_counts_include_extra_categories(client: TestClient, seeded: Session):
    html = client.get("/").text
    # Dizi & Film: 10 servis + Amazon Prime (ek kategori)
    start = html.index('href="/kategori/dizi-film"')
    assert '<span class="category-count">13</span>' in html[start : start + 400]


def test_last_check_label(client: TestClient, db: Session):
    service = make_service(db)
    finished = datetime.now(UTC) - timedelta(minutes=5)
    db.add(
        CheckRun(
            service=service,
            started_at=finished - timedelta(seconds=3),
            finished_at=finished,
            trigger=CheckTrigger.SCHEDULE,
            result=CheckResult.UNCHANGED,
        )
    )
    db.flush()
    html = client.get("/").text
    assert f"Son kontrol: {format_check_day(finished)}" in html
    assert not re.search(r"Son kontrol: [^<]*\d\d:\d\d", html)  # ziyaretçiye saat gösterilmez
    label = client.get(f"/{service.slug}").text.split("Son kontrol</p>")[1].split("</div>")[0]
    assert format_check_day(finished) in label and not re.search(r"\d\d:\d\d", label)
    assert "henüz yapılmadı" not in html


def test_latest_increase_cards(client: TestClient, db: Session):
    service = make_service(db, "Zamlı Servis")
    plan = make_plan(db, service)
    add_price(db, plan, "100.00", date(2025, 1, 1))
    add_price(db, plan, "125.00", date(2026, 1, 1))

    html = client.get("/").text
    section = html[html.index("En son zam alanlar") : html.index('id="servisler-baslik"')]
    assert "Zamlı Servis" in section
    assert "+%25,0" in section
    assert "100,00 ₺" in section and "125,00 ₺" in section


@pytest.mark.parametrize("value", ["populer", "en-ucuz", "yillik-artis", "son-zam", "gecersiz", "<script>"])
def test_sort_parameter(client: TestClient, seeded: Session, value: str):
    res = client.get("/", params={"sirala": value})
    assert res.status_code == 200
    assert "<script>" not in res.text.replace("<script src=", "")


def test_cheapest_sort_puts_priced_services_first(client: TestClient, seeded: Session):
    html = client.get("/", params={"sirala": "en-ucuz"}).text
    first_cards = html[html.index('class="service-grid"') :]
    # En ucuz aylık: iCloud+ 49,99 < Microsoft 365 76,99; fiyatsızlar sonra
    assert first_cards.index("iCloud+") < first_cards.index("Microsoft 365") < first_cards.index("veri bekleniyor")


def test_services_start_with_the_most_popular(client: TestClient, seeded: Session):
    html = client.get("/").text
    links = re.findall(r'class="card service-card[^"]*" href="/([^"]+)"', html)
    assert links[:5] == ["spotify", "youtube-premium", "claude", "chatgpt", "netflix"]
    assert '?sirala=populer" aria-current="true">En popüler</a>' in html


def test_header_buttons_and_footer(client: TestClient, seeded: Session):
    html = client.get("/").text
    header, footer = html[: html.index("</header>")], html[html.index("<footer") :]
    for button, name in (("geri", "Geri"), ("ileri", "İleri"), ("yenile", "Sayfayı yenile")):
        assert f'<button type="button" id="sayfa-{button}" aria-label="{name}"' in header
    assert "js/page-tools.js" in html and 'class="brand-lira"' in header
    assert header.index(">Karşılaştır<") < header.index(">Bize ulaşın<")  # menüde, Karşılaştır'ın yanında
    assert "bildir" not in footer and "ulaşın" not in footer.lower()


def test_service_names_are_escaped(client: TestClient, db: Session):
    make_service(db, '<img src=x onerror="alert(1)">', initials="<b>")
    html = client.get("/").text
    assert '<img src=x onerror="alert(1)">' not in html
    assert "&lt;img src=x onerror=&#34;alert(1)&#34;&gt;" in html
    assert "&lt;b&gt;" in html


def test_category_colors_css(client: TestClient, seeded: Session):
    res = client.get("/renkler.css")
    assert res.status_code == 200
    assert res.headers["content-type"] == "text/css; charset=utf-8"
    assert "{--dot:#A78BFA}" in res.text


def test_invalid_category_color_is_not_written_to_css(client: TestClient, db: Session):
    from tests.factories import make_category

    # Sütun 7 karakterle sınırlı; bu sınıra sığan bozuk bir değer bile CSS'e yazılmamalı
    bad = make_category(db, color="red;}a{")
    css = client.get("/renkler.css").text
    assert f".cat-{bad.id}" not in css
    assert "red;}a{" not in css


def test_static_assets(client: TestClient):
    for path in (
        "/static/css/site.css",
        "/static/js/theme-init.js",
        "/static/js/theme.js",
        "/static/fonts/inter-latin-ext-wght-normal.woff2",
        "/static/fonts/space-grotesk-latin-ext-wght-normal.woff2",
    ):
        assert client.get(path).status_code == 200, path


def test_theme_scripts_do_not_use_inner_html(client: TestClient):
    for path in ("/static/js/theme-init.js", "/static/js/theme.js"):
        assert "innerHTML" not in client.get(path).text


def test_hero_has_no_counts(client: TestClient, seeded: Session):
    html = client.get("/").text
    assert 'id="aboneliklerim-kutu"' in html and " style=" not in html
    assert "hero-stats" not in html  # karşılama alanında sayı gösterilmez


def test_design_files_are_revalidated(client: TestClient):
    """Tasarım değişince ziyaretçi eski CSS/JS'te kalmaz."""
    for path in ("css/site.css", "js/effects.js"):
        assert client.get(f"/static/{path}").headers["cache-control"] == "no-cache"
