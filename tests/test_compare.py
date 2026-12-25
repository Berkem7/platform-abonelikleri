"""Karşılaştırma hesapları, vurgulama kuralları ve /karsilastir sayfası."""

import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import get_db
from app.main import app
from app.models.enums import Channel, Currency, Period, PriceStatus
from app.services.search import active_services
from app.services.compare import SUGGESTIONS, build_rows, count_wins, parse_selection, suggested_groups
from app.services.pricing import load_summaries
from scripts.seed import DEFAULT_SEED_PATH, load_seed, run_seed
from tests.factories import add_price, make_plan, make_service

TODAY = date(2026, 12, 5)


@pytest.fixture
def client(db: Session, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr("app.routers.public.today_istanbul", lambda: TODAY)
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def summaries_for(db: Session, *services):
    by_id = {s.service.id: s for s in load_summaries(db, TODAY)}
    return [by_id[s.id] for s in services]


def rows_by_key(db: Session, *services):
    return {row.key: row for row in build_rows(summaries_for(db, *services))}


def values(row):
    return [c.value for c in row.cells]


def highlights(row):
    return [c.highlight for c in row.cells]


@pytest.fixture
def two_services(db: Session):
    """Dizi A: Temel 100 / Premium 300 aylık, Temel yıllık 1000; 80 → 100 zam (%25).
    Dizi B: Temel 120 / Premium 250 aylık; yıllık paket yok; 100 → 120 zam (%20)."""
    a = make_service(db, "Dizi A", slug="dizi-a")
    a_basic = make_plan(db, a, "Temel")
    add_price(db, a_basic, "80.00", date(2025, 1, 1))
    add_price(db, a_basic, "100.00", date(2026, 5, 1))
    add_price(db, make_plan(db, a, "Premium"), "300.00", date(2026, 1, 1))
    add_price(db, make_plan(db, a, "Temel", period=Period.YEARLY), "1000.00", date(2026, 1, 1))

    b = make_service(db, "Dizi B", slug="dizi-b")
    b_basic = make_plan(db, b, "Temel")
    add_price(db, b_basic, "100.00", date(2025, 1, 1))
    add_price(db, b_basic, "120.00", date(2026, 9, 1))
    add_price(db, make_plan(db, b, "Premium"), "250.00", date(2026, 1, 1))
    return a, b


def test_rows_values(db: Session, two_services):
    rows = rows_by_key(db, *two_services)
    assert values(rows["cheapest"]) == [Decimal("100.00"), Decimal("120.00")]
    assert values(rows["top"]) == [Decimal("300.00"), Decimal("250.00")]
    assert values(rows["annual"]) == [Decimal("1200.00"), Decimal("1440.00")]
    assert values(rows["yearly"]) == [Decimal("1000.00"), None]
    assert rows["yearly"].cells[0].detail_amount == Decimal("83.33")
    assert rows["yearly"].cells[1].empty_text == "Yok"
    assert values(rows["increase"]) == [Decimal("25.0"), Decimal("20.0")]
    assert rows["increase"].cells[1].on == "1 Eyl 2026"


def test_rows_highlight_lowest(db: Session, two_services):
    rows = rows_by_key(db, *two_services)
    assert highlights(rows["cheapest"]) == [True, False]
    assert highlights(rows["top"]) == [False, True]
    assert highlights(rows["annual"]) == [True, False]
    assert highlights(rows["yearly"]) == [False, False]  # tek değer: vurgu yok
    assert highlights(rows["increase"]) == [False, True]


def test_annual_cost_for_yearly_only_service(db: Session):
    s = make_service(db, "Yıllıkçı")
    add_price(db, make_plan(db, s, "Bireysel", period=Period.YEARLY), "600.00", date(2026, 1, 1))
    m = make_service(db, "Aylıkçı")
    add_price(db, make_plan(db, m), "60.00", date(2026, 1, 1))

    rows = rows_by_key(db, s, m)
    assert values(rows["annual"]) == [Decimal("600.00"), Decimal("720.00")]
    assert highlights(rows["annual"]) == [True, False]


def test_ties_are_all_highlighted(db: Session):
    a = make_service(db, "Eş 1")
    add_price(db, make_plan(db, a), "99.99", date(2026, 1, 1))
    b = make_service(db, "Eş 2")
    add_price(db, make_plan(db, b), "99.99", date(2026, 1, 1))
    c = make_service(db, "Pahalı")
    add_price(db, make_plan(db, c), "150.00", date(2026, 1, 1))

    assert highlights(rows_by_key(db, a, b, c)["cheapest"]) == [True, True, False]


def test_different_currencies_are_not_compared(db: Session):
    tl = make_service(db, "TL")
    add_price(db, make_plan(db, tl), "500.00", date(2026, 1, 1))
    usd = make_service(db, "Dolar")
    add_price(db, make_plan(db, usd, currency=Currency.USD), "20.00", date(2026, 1, 1))

    row = rows_by_key(db, tl, usd)["cheapest"]
    assert [c.currency for c in row.cells] == [Currency.TRY, Currency.USD]
    assert highlights(row) == [False, False]


def test_missing_values_are_never_highlighted(db: Session):
    priced = make_service(db, "Fiyatlı")
    add_price(db, make_plan(db, priced), "50.00", date(2026, 1, 1))
    pending = make_service(db, "Bekleyen")
    add_price(db, make_plan(db, pending), "10.00", date(2026, 1, 1), status=PriceStatus.PENDING)
    other = make_service(db, "Diğer")
    add_price(db, make_plan(db, other), "70.00", date(2026, 1, 1))

    row = rows_by_key(db, priced, pending, other)["cheapest"]
    assert values(row) == [Decimal("50.00"), None, Decimal("70.00")]
    assert highlights(row) == [True, False, False]


def test_yearly_option_unknown_when_plan_exists_without_price(db: Session):
    s = make_service(db, "Bilinmeyen yıllık")
    add_price(db, make_plan(db, s), "50.00", date(2026, 1, 1))
    make_plan(db, s, period=Period.YEARLY)  # yıllık paket var, fiyatı doğrulanmamış

    cell = rows_by_key(db, s)["yearly"].cells[0]
    assert cell.value is None and cell.empty_text == "—"


def test_top_plan_prefers_monthly_try(db: Session):
    s = make_service(db, "Kanallı")
    add_price(db, make_plan(db, s, "Bireysel"), "100.00", date(2026, 1, 1))
    add_price(db, make_plan(db, s, "Aile"), "200.00", date(2026, 1, 1))
    add_price(db, make_plan(db, s, "Aile", channel=Channel.APP_STORE), "250.00", date(2026, 1, 1))
    add_price(db, make_plan(db, s, "Aile", period=Period.YEARLY), "2000.00", date(2026, 1, 1))
    add_price(db, make_plan(db, s, "Pro", currency=Currency.USD), "999.00", date(2026, 1, 1))

    cell = rows_by_key(db, s)["top"].cells[0]
    assert cell.value == Decimal("250.00")
    assert cell.plan.channel == Channel.APP_STORE


@pytest.mark.parametrize(
    ("raw", "slugs", "unknown", "truncated"),
    [
        (["netflix,disney-plus"], ["netflix", "disney-plus"], [], False),
        (["netflix", "disney-plus"], ["netflix", "disney-plus"], [], False),
        (["Netflix, netflix ,", "netflix"], ["netflix"], [], False),
        (["netflix,yok-boyle"], ["netflix"], ["yok-boyle"], False),
        (["a,b,c,d"], ["a", "b", "c"], [], True),
        ([], [], [], False),
    ],
)
def test_parse_selection(raw, slugs, unknown, truncated):
    known = {"netflix", "disney-plus", "a", "b", "c", "d"}
    parsed = parse_selection(raw, known)
    assert (parsed.slugs, parsed.unknown, parsed.truncated) == (slugs, unknown, truncated)


# ---------- Sayfa ----------


def cells_of(html: str, label: str) -> list[tuple[bool, str]]:
    """Başlık kartındaki servis satırları: (vurgulu mu, servis adı ve baş harfleri hariç metin)."""
    section = html.split(f"<h2>{label}</h2>")[1].split("</section>")[0]
    result = []
    for cls, body in re.findall(r'<li class="duel-row(.*?)">(.*?)</li>', section, re.S):
        text = re.sub(r"<[^>]+>", " ", re.sub(r'<span class="(?:duel-name|avatar[^"]*)".*?</span>', "", body, flags=re.S))
        result.append(("is-best" in cls, re.sub(r"\s+", " ", text).strip()))
    return result


def test_compare_page(client: TestClient, db: Session, two_services):
    html = client.get("/karsilastir", params={"s": "dizi-a,dizi-b"}).text
    assert "<title>Dizi A, Dizi B karşılaştırma — Platform Abonelikleri</title>" in html
    assert '<link rel="canonical" href="http://localhost:8000/karsilastir?s=dizi-a,dizi-b">' in html

    cheapest = cells_of(html, "En ucuz paket")
    assert cheapest[0][0] and "100,00 ₺" in cheapest[0][1] and "En uygun" in cheapest[0][1]
    assert not cheapest[1][0] and "120,00 ₺" in cheapest[1][1]

    annual = cells_of(html, "En ucuz paketle 1 yıllık maliyet")
    assert "1.200,00 ₺" in annual[0][1] and "12 × aylık" in annual[0][1]
    assert "1.440,00 ₺" in annual[1][1]

    yearly = cells_of(html, "Yıllık ödeme seçeneği")
    assert "1.000,00 ₺" in yearly[0][1] and "ayda 83,33 ₺" in yearly[0][1]
    assert yearly[1][1] == "Yok"

    increase = cells_of(html, "Son zam oranı")
    assert "+%25,0" in increase[0][1] and "+%20,0" in increase[1][1] and increase[1][0]


def test_compare_page_form_keeps_selection(client: TestClient, db: Session, two_services):
    html = client.get("/karsilastir", params=[("s", "dizi-b"), ("s", "dizi-a")]).text
    selects = re.findall(r'<select id="servis-\d" name="s".*?</select>', html, re.S)
    assert len(selects) == 3
    assert '<option value="dizi-b" selected ' in selects[0]
    assert '<option value="dizi-a" selected ' in selects[1]
    assert " selected " not in selects[2]


def test_compare_page_messages(client: TestClient, db: Session):
    run_seed(db, load_seed(DEFAULT_SEED_PATH))
    db.flush()

    empty = client.get("/karsilastir").text
    assert "Karşılaştırmak istediğiniz servisleri yukarıdan seçin." in empty

    one = client.get("/karsilastir", params={"s": "netflix"}).text
    assert "en az 2 servis seçin" in one

    unknown = client.get("/karsilastir", params={"s": "netflix,<script>x,disney-plus"}).text
    assert "Bulunamayan servis: &lt;script&gt;x" in unknown

    many = client.get("/karsilastir", params={"s": "netflix,disney-plus,spotify,icloud-plus"}).text
    assert "ilk 3 servis gösteriliyor" in many
    assert "iCloud+</a>" not in many.split('class="vs-cards')[1].split('vs-ideas')[0]


def test_compare_netflix_disney_without_approved_prices(client: TestClient, db: Session):
    """İki servisin de onaylı fiyatı yokken tüm hücreler '—', vurgu yok."""
    run_seed(db, load_seed(DEFAULT_SEED_PATH))
    db.flush()

    html = client.get("/karsilastir", params={"s": "netflix,disney-plus"}).text
    for label in ("En ucuz paket", "En üst paket", "En ucuz paketle 1 yıllık maliyet", "Son zam oranı"):
        assert cells_of(html, label) == [(False, "—"), (False, "—")]
    # Netflix'in tanımlı yıllık paketi yok → "Yok"; Disney+'ın var ama fiyatı doğrulanmamış → "—"
    assert cells_of(html, "Yıllık ödeme seçeneği") == [(False, "Yok"), (False, "—")]
    assert "249,9" not in html and "449,9" not in html  # bekleyen fiyatlar


def test_monthly_and_yearly_prices_are_not_compared(db: Session):
    monthly = make_service(db, "Aylıkçı", slug="aylikci")
    add_price(db, make_plan(db, monthly), "100.00", date(2026, 1, 1))
    yearly = make_service(db, "Yıllıkçı", slug="yillikci")
    add_price(db, make_plan(db, yearly, period=Period.YEARLY), "900.00", date(2026, 1, 1))
    rows = rows_by_key(db, monthly, yearly)
    assert highlights(rows["cheapest"]) == [False, False] and [c.bar for c in rows["cheapest"].cells] == [None, None]
    assert highlights(rows["annual"]) == [False, True]  # 1.200 / 900: ikisi de 1 yıllık
    assert [c.bar for c in rows["annual"].cells] == [100, 75]


def test_wins_and_suggestions(client: TestClient, db: Session, two_services):
    rows = build_rows(summaries_for(db, *two_services))
    assert count_wins(rows) == [sum(row.cells[i].highlight for row in rows) for i in (0, 1)]
    assert "Hazır karşılaştırmalar" not in client.get("/karsilastir").text  # bu servisler sitede yok

    run_seed(db, load_seed(DEFAULT_SEED_PATH))
    db.flush()
    assert len(suggested_groups(active_services(db), [])) == len(SUGGESTIONS)  # listedeki her servis sitede var
    link = 'href="/karsilastir?s=netflix,disney-plus,hbo-max"'
    assert link in client.get("/karsilastir").text
    assert link not in client.get("/karsilastir?s=netflix,disney-plus,hbo-max").text  # zaten açık
