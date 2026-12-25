"""Son zamlar listesi ve /zamlar sayfası."""

from collections.abc import Iterator
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import get_db
from app.main import app
from app.models.enums import Currency, PriceStatus
from app.services.increases import IncreasePeriod, list_increases, paginate
from app.services.pricing import load_summaries
from app.timeutil import months_before
from tests.factories import add_price, make_category, make_plan, make_service

TODAY = date(2026, 12, 5)


@pytest.fixture
def client(db: Session, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr("app.routers.public.today_istanbul", lambda: TODAY)
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def increase_history(db: Session, name: str, dates_amounts: list[tuple[date, str]], **kw):
    service = make_service(db, name, **kw)
    plan = make_plan(db, service)
    for day, amount in dates_amounts:
        add_price(db, plan, amount, day)
    return service, plan


def rows_for(db: Session, period=None, **kw):
    return list_increases(load_summaries(db, TODAY, **kw), TODAY, period)


def test_months_before():
    assert months_before(date(2026, 12, 5), 6) == date(2026, 6, 5)
    assert months_before(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert months_before(date(2026, 1, 15), 2) == date(2025, 11, 15)


def test_period_cutoffs():
    assert IncreasePeriod.DAYS_30.since(TODAY) == date(2026, 11, 5)
    assert IncreasePeriod.MONTHS_6.since(TODAY) == date(2026, 6, 5)
    assert IncreasePeriod.YEAR_1.since(TODAY) == date(2025, 12, 5)
    assert IncreasePeriod.parse("6-ay") is IncreasePeriod.MONTHS_6
    assert IncreasePeriod.parse("gecersiz") is None


def test_lists_every_increase_newest_first(db: Session):
    increase_history(db, "A", [(date(2024, 1, 1), "10.00"), (date(2025, 1, 1), "12.00"), (date(2026, 11, 20), "15.00")])
    increase_history(db, "B", [(date(2026, 1, 1), "100.00"), (date(2026, 7, 1), "150.00")])

    rows = rows_for(db)
    assert [(r.summary.service.name, r.increase.date) for r in rows] == [
        ("A", date(2026, 11, 20)),
        ("B", date(2026, 7, 1)),
        ("A", date(2025, 1, 1)),
    ]
    assert rows[1].increase.pct == 50


def test_excludes_decreases_pending_rejected_and_future(db: Session):
    service, plan = increase_history(db, "C", [(date(2026, 1, 1), "100.00"), (date(2026, 3, 1), "80.00")])
    add_price(db, plan, "120.00", date(2026, 5, 1), status=PriceStatus.PENDING)
    add_price(db, plan, "130.00", date(2026, 6, 1), status=PriceStatus.REJECTED)
    add_price(db, plan, "140.00", date(2027, 1, 1))  # onaylı ama ileri tarihli

    assert rows_for(db) == []


def test_currency_change_is_not_an_increase(db: Session):
    service = make_service(db, "Döviz")
    plan = make_plan(db, service, currency=Currency.USD)
    add_price(db, plan, "5.00", date(2026, 1, 1), currency=Currency.USD)
    add_price(db, plan, "200.00", date(2026, 6, 1), currency=Currency.TRY)
    assert rows_for(db) == []


def test_period_filter(db: Session):
    increase_history(db, "Yeni", [(date(2026, 1, 1), "10.00"), (date(2026, 11, 10), "11.00")])
    increase_history(db, "Orta", [(date(2026, 1, 1), "10.00"), (date(2026, 8, 1), "11.00")])
    increase_history(db, "Eski", [(date(2024, 1, 1), "10.00"), (date(2025, 3, 1), "11.00")])

    def names(period):
        return [r.summary.service.name for r in rows_for(db, period)]

    assert names(IncreasePeriod.DAYS_30) == ["Yeni"]
    assert names(IncreasePeriod.MONTHS_6) == ["Yeni", "Orta"]
    assert names(IncreasePeriod.YEAR_1) == ["Yeni", "Orta"]
    assert names(None) == ["Yeni", "Orta", "Eski"]


def test_category_filter_includes_extra_categories(db: Session):
    music = make_category(db, "Müzik")
    increase_history(db, "Müzikçi", [(date(2026, 1, 1), "10.00"), (date(2026, 2, 1), "12.00")], category=music)
    extra, _ = increase_history(db, "Ekli", [(date(2026, 1, 1), "10.00"), (date(2026, 3, 1), "12.00")])
    extra.extra_categories.append(music)
    increase_history(db, "Başka", [(date(2026, 1, 1), "10.00"), (date(2026, 4, 1), "12.00")])
    db.flush()

    names = {r.summary.service.name for r in rows_for(db, category_id=music.id)}
    assert names == {"Müzikçi", "Ekli"}


def test_paginate():
    items = list(range(120))
    first = paginate(items, None, size=50)
    assert first.items == list(range(50)) and first.number == 1 and first.total_pages == 3
    assert not first.has_prev and first.has_next
    last = paginate(items, 3, size=50)
    assert last.items == list(range(100, 120)) and not last.has_next
    assert paginate(items, 99, size=50).number == 3  # sınır dışı → son sayfa
    assert paginate([], 1).total_pages == 1


# ---------- Sayfa ----------


def test_increases_page(client: TestClient, db: Session):
    increase_history(db, "Zamcı", [(date(2026, 1, 1), "189.99"), (date(2026, 11, 1), "259.99")])

    html = client.get("/zamlar").text
    assert "Zamcı" in html
    assert "189,99 ₺" in html and "259,99 ₺" in html
    assert "+%36,8" in html
    assert "1 Kas 2026" in html


def test_increases_page_empty_and_filters(client: TestClient, db: Session):
    increase_history(db, "Eski Zam", [(date(2024, 1, 1), "10.00"), (date(2025, 1, 1), "12.00")])

    assert "Eski Zam" in client.get("/zamlar").text
    filtered = client.get("/zamlar", params={"donem": "30-gun"}).text
    assert "Eski Zam" not in filtered
    assert "Bu filtreye uyan onaylı zam yok." in filtered
    assert 'content="noindex, follow"' in filtered


@pytest.mark.parametrize(
    "params", [{"donem": "<script>"}, {"kategori": "yok"}, {"sayfa": "abc"}, {"sayfa": "-1"}, {"sayfa": "9999999999"}]
)
def test_increases_page_invalid_params(client: TestClient, db: Session, params):
    res = client.get("/zamlar", params=params)
    assert res.status_code == 200
    assert "<script>" not in res.text.replace("<script src=", "")


@pytest.mark.parametrize("page", ["²", "٣", "-1", "1e9", "99999999"])
def test_strange_page_numbers_do_not_break_the_page(client: TestClient, db: Session, page):
    assert client.get("/zamlar", params={"sayfa": page}).status_code == 200


def test_increases_page_pagination_links(client: TestClient, db: Session, monkeypatch):
    # Sayfa boyutu 50 yerine 2: az veriyle 3 sayfa oluşsun
    monkeypatch.setattr(paginate, "__defaults__", (2,))
    for i in range(5):
        increase_history(db, f"S{i}", [(date(2026, 1, 1), "10.00"), (date(2026, 2, i + 1), "12.00")])

    html = client.get("/zamlar", params={"donem": "1-yil"}).text
    assert "Sayfa 1 / 3" in html
    assert 'href="/zamlar?donem=1-yil&amp;sayfa=2"' in html
    page3 = client.get("/zamlar", params={"donem": "1-yil", "sayfa": "3"}).text
    assert "Sayfa 3 / 3" in page3
    assert 'href="/zamlar?donem=1-yil&amp;sayfa=2" rel="prev"' in page3
