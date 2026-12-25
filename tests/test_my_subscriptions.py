"""/aboneliklerim: seçilebilir paketler, tutarların tam sayı hali ve sayfa bağlantıları."""

import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from selectolax.lexbor import LexborHTMLParser
from sqlalchemy.orm import Session

from app.db import get_db
from app.main import app
from app.models import FxRate
from app.models.enums import Channel, Currency, Period, PriceStatus
from app.services.my_subscriptions import latest_fx_rate, minor_units, subscription_options
from app.services.pricing import load_summaries
from tests.factories import add_price, make_category, make_plan, make_service

TODAY = date(2026, 12, 22)


@pytest.fixture
def client(db: Session, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr("app.routers.public.today_istanbul", lambda: TODAY)
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def boxes(html: str) -> dict[str, dict]:
    return {n.attributes["data-paket"]: n.attributes for n in LexborHTMLParser(html).css(".my-plan input")}


def test_minor_units_are_exact():
    assert [minor_units(Decimal(x)) for x in ("60.00", "119.99", "0.29", "114999.90")] == [6000, 11999, 29, 11499990]


def test_only_current_approved_prices_are_offered(db: Session):
    spotify = make_service(db, "Spotify")
    student = make_plan(db, spotify, "Öğrenci")
    add_price(db, student, "50.00", date(2025, 1, 1))
    add_price(db, student, "60.00", date(2026, 1, 1))
    add_price(db, student, "70.00", date(2027, 1, 1))  # henüz geçerli değil
    add_price(db, make_plan(db, spotify, "Bekleyen"), "10.00", date(2026, 1, 1), status=PriceStatus.PENDING)
    make_plan(db, make_service(db, "Fiyatsız"), "Super")

    [group] = subscription_options(load_summaries(db, TODAY))
    [option] = group.services
    assert option.service.name == "Spotify"
    assert [(p.prices.plan.name, p.minor) for p in option.plans] == [("Öğrenci", 6000)]


def test_groups_follow_category_order_and_turkish_alphabet(db: Session):
    first, second = make_category(db, "Müzik"), make_category(db, "Oyun")
    extra = make_service(db, "Zeta", first)
    extra.extra_categories.append(second)
    for service in (make_service(db, "Oyunlar", second), extra, make_service(db, "Çalar", first), make_service(db, "Dinle", first)):
        add_price(db, make_plan(db, service), "10.00", date(2026, 1, 1))
    db.flush()
    groups = subscription_options(load_summaries(db, TODAY))
    # Ek kategorisi olan servis iki kez listelenmez
    assert [(g.category.name, [s.service.name for s in g.services]) for g in groups] == [
        ("Müzik", ["Çalar", "Dinle", "Zeta"]), ("Oyun", ["Oyunlar"])]


def test_page_lists_plans_with_amounts(client: TestClient, db: Session):
    db.add_all([FxRate(date=date(2026, 12, 21), usd_try=Decimal("51.0000")), FxRate(date=date(2026, 12, 22), usd_try=Decimal("51.4670"))])
    service = make_service(db, "Örnek", slug="ornek")
    for name, amount, kw in (
        ("Bireysel", "115.00", {}),
        ("Yıllık paket", "1299.90", {"period": Period.YEARLY, "channel": Channel.APP_STORE}),
        ("Plus", "20.00", {"currency": Currency.USD}),
        ("Reklamsız eklentisi", "59.90", {}),
    ):
        add_price(db, make_plan(db, service, name, **kw), amount, date(2026, 1, 1), currency=kw.get("currency", Currency.TRY))
    res = client.get("/aboneliklerim")
    assert res.status_code == 200
    found = boxes(res.text)
    assert {k: (v["data-tutar"], v["data-para"], v["data-donem"]) for k, v in found.items()} == {
        "Bireysel": ("11500", "TRY", "monthly"), "Yıllık paket": ("129990", "TRY", "yearly"),
        "Plus": ("2000", "USD", "monthly"), "Reklamsız eklentisi": ("5990", "TRY", "monthly")}
    # Mağaza fiyatı da olan serviste web paketinin web olduğu yazılır
    assert found["Bireysel"]["data-kanal"] == "Web" and found["Yıllık paket"]["data-kanal"] == "App Store"
    assert [k for k, v in found.items() if "data-eklenti" in v] == ["Reklamsız eklentisi"]
    assert 'data-kur="514670"' in res.text and "1 $ = 51,4670 ₺" in res.text and "22 Ara 2026" in res.text
    assert 'data-ara="ornek ornek muzik"' in res.text
    assert not re.search(r"<script(?![^>]*\bsrc=)", res.text) and " style=" not in res.text  # CSP


def test_page_without_rate_keeps_dollars_separate(client: TestClient, db: Session):
    assert latest_fx_rate(db) is None
    html = client.get("/aboneliklerim").text
    assert "data-kur" not in html and "Döviz kuru henüz alınmadı" in html


def test_tax_excluded_service_is_marked(client: TestClient, db: Session):
    for slug in ("grok", "baska"):
        add_price(db, make_plan(db, make_service(db, slug, slug=slug), slug), "379.99", date(2026, 1, 1))
    found = boxes(client.get("/aboneliklerim").text)
    assert not found["grok"]["data-kanal"]  # sadece webde satılan
    assert "data-vergisiz" in found["grok"] and "data-vergisiz" not in found["baska"]


def test_page_is_linked_everywhere(client: TestClient, db: Session):
    home = client.get("/").text
    assert re.search(r'href="/aboneliklerim" class="nav-highlight"><svg.*?</svg>Aboneliklerim</a>', home)
    assert '<a class="button" href="/aboneliklerim">Toplamımı hesapla</a>' in home
    assert 'href="/aboneliklerim" aria-current="page"' in client.get("/aboneliklerim").text
    assert "/aboneliklerim</loc>" in client.get("/sitemap.xml").text
    assert "listeniz sadece tarayıcınızda saklanır" in client.get("/gizlilik").text
