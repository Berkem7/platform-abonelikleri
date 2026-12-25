"""Geçerlilik tarihi bilinmeyen onaylı fiyat: fiyat görünür, tarihe bağlı bilgiler gösterilmez."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CheckRun, PricePoint, Service
from app.models.enums import CheckResult, CheckTrigger, PriceStatus
from app.services.pricing import SortMode, change_label, chart_series, latest_increases, load_summaries, seen_label, sort_summaries, timing_label
from tests.factories import add_price, make_plan, make_service
from tests.test_admin import (  # noqa: F401 (fixture'lar)
    EMAIL,
    admin,
    client,
    clock,
    fresh_limiter,
    login,
    pending_point,
    seeded,
    totp_key,
)

TODAY = date(2026, 12, 8)


def undated(db: Session, plan, amount: str, seen: date) -> PricePoint:
    point = add_price(db, plan, amount, None)
    point.effective_date_unknown = True
    point.observed_at = datetime(seen.year, seen.month, seen.day, 9, 0, tzinfo=UTC)
    db.flush()
    return point


def summary_of(db: Session, service):
    return next(s for s in load_summaries(db, TODAY) if s.service.id == service.id)


# ---------- Hesaplar ----------


def test_current_price_with_unknown_date_shows_price_only(db):
    service = make_service(db)
    plan = make_plan(db, service)
    add_price(db, plan, "100.00", date(2025, 6, 1))
    undated(db, plan, "150.00", date(2026, 1, 1))

    summary = summary_of(db, service)
    [pp] = summary.plans
    assert pp.current.amount == Decimal("150.00")  # fiyat görünür
    assert pp.current_since is None and summary.last_change is None and summary.latest_change is None
    assert pp.increases == [] and summary.last_increase is None  # zam tarihi bilinmiyor
    assert summary.yearly_change is None

    [series] = chart_series(summary, TODAY)
    # Tarihi bilinmeyen fiyat çizilmez; eski fiyat bugüne uzatılıp güncelmiş gibi gösterilmez
    assert series["points"] == [{"d": "2025-06-01", "v": "100.00", "t": "100,00 ₺", "w": "1 Haz 2025"}]


def test_unknown_date_before_last_year_does_not_block_yearly_change(db):
    service = make_service(db)
    plan = make_plan(db, service)
    undated(db, plan, "80.00", date(2024, 6, 1))  # görüldüğü gün bile 1 yıldan eski
    add_price(db, plan, "100.00", date(2025, 6, 1))
    add_price(db, plan, "120.00", date(2026, 3, 1))

    summary = summary_of(db, service)
    assert summary.yearly_change == Decimal("20.0")
    assert summary.last_change == date(2026, 3, 1)
    # 80 → 100 zammının tarihi (yeni fiyatın tarihi) biliniyor
    assert [(i.old.amount, i.date) for i in summary.plans[0].increases] == [
        (Decimal("80.00"), date(2025, 6, 1)), (Decimal("100.00"), date(2026, 3, 1)),
    ]


def test_unknown_date_inside_last_year_hides_yearly_change(db):
    service = make_service(db)
    plan = make_plan(db, service)
    add_price(db, plan, "100.00", date(2025, 6, 1))
    undated(db, plan, "110.00", date(2026, 1, 1))  # gerçekte 1 yıl öncesinden de geçerli olabilir
    add_price(db, plan, "120.00", date(2026, 6, 1))

    summary = summary_of(db, service)
    assert summary.yearly_change is None
    assert summary.last_change == date(2026, 6, 1)
    assert summary.last_increase.date == date(2026, 6, 1) and summary.last_increase.pct == Decimal("9.1")


def test_latest_change_with_unknown_date_in_another_plan(db):
    service = make_service(db)
    known = make_plan(db, service, name="Bireysel")
    other = make_plan(db, service, name="Aile")
    add_price(db, known, "100.00", date(2026, 6, 1))
    point = undated(db, other, "200.00", date(2026, 1, 1))
    assert summary_of(db, service).latest_change == date(2026, 6, 1)

    point.observed_at = datetime(2026, 9, 1, tzinfo=UTC)  # ne zaman değiştiği bilinmiyor: bilinen son değişim yazar
    db.flush()
    assert summary_of(db, service).latest_change == date(2026, 6, 1)


def test_change_label_never_claims_more_than_known(db):
    plan = make_plan(db, make_service(db))
    point = add_price(db, plan, "100.00", date(2026, 12, 8))
    assert change_label(point) == seen_label(point) == "8 Ara 2026"  # kesin gün

    point.date_is_latest = True
    assert change_label(point) is None and seen_label(point) == "görüldü: Aralık 2026"  # eski fiyat hiç görülmedi
    for old_seen, text in ((date(2026, 12, 1), "Aralık 2026"), (date(2026, 6, 1), "Aralık 2026"), (date(2025, 11, 29), "Aralık 2026")):
        point.old_price_seen_on = old_seen
        assert change_label(point) == text


def test_timing_label_is_always_a_date(db):
    point = add_price(db, make_plan(db, make_service(db)), "100.00", date(2025, 1, 23))
    assert timing_label(point, TODAY) == "23 Oca 2025"  # kesin gün

    point.date_is_latest = True
    assert timing_label(point, TODAY) == "Ocak 2025"  # hiç değişmedi: bilinen en eski ay
    point.effective_from = date(2026, 12, 1)  # yeni gördük: aralıkta zam gelmiş gibi okunmasın
    assert timing_label(point, TODAY) is None and timing_label(point, date(2027, 3, 1)) == "Aralık 2026"
    point.old_price_seen_on = date(2026, 6, 1)
    assert timing_label(point, TODAY) == "Aralık 2026"  # aralık yazılmaz: yeni fiyatın ilk görüldüğü ay


def test_pages_show_price_date_without_sentences(client, seeded):
    netflix = seeded.scalars(select(Service).where(Service.slug == "netflix")).one()
    point = add_price(seeded, netflix.plans[0], "199.99", date(2025, 1, 23))
    point.effective_from, point.date_is_latest, point.effective_date_unknown, point.old_price_seen_on = date(2025, 1, 23), True, False, None
    seeded.commit()
    for path in ("/netflix", "/kategori/dizi-film"):
        html = client.get(path).text
        assert "En son fiyat tarihi" in html and "Ocak 2025" in html and "beri aynı" not in html


def test_increase_without_exact_day_is_not_ranked_as_newest(db):
    for name, day in (("Kesin", date(2026, 10, 3)), ("Belirsiz", date(2026, 12, 1))):
        plan = make_plan(db, make_service(db, name))
        add_price(db, plan, "100.00", date(2025, 1, 1))
        point = add_price(db, plan, "120.00", day)
    point.date_is_latest, point.old_price_seen_on = True, date(2026, 6, 1)  # haziranda da zamlanmış olabilir
    db.flush()
    summaries = load_summaries(db, TODAY)
    for ordered in (latest_increases(summaries), sort_summaries(summaries, SortMode.LAST_INCREASE)):
        assert [s.service.name for s in ordered] == ["Kesin", "Belirsiz"]


# ---------- Onay ekranı ----------


def approve(client, csrf, point, **data):
    return client.post(f"/yonetim/onay/{point.id}/onayla", data={
        "csrf_token": csrf, "source_url": "https://help.netflix.com/tr/node/24926", "source_type": "official_page",
        **data,
    }, follow_redirects=False)


def test_review_page_has_unknown_date_checkbox(client, seeded, admin, clock):
    login(client, admin[1], clock)
    point = pending_point(seeded, "netflix", "Temel")
    html = client.get(f"/yonetim/onay/{point.id}").text
    assert 'name="effective_date_unknown"' in html and "Geçerlilik tarihi bilinmiyor" in html


def test_approve_with_unknown_date(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "netflix", "Temel")
    # Kutu işaretliyse formda kalan tarih kullanılmaz
    res = approve(client, csrf, point, effective_from="2026-12-05", effective_date_unknown="on")
    assert res.status_code == 303

    seeded.refresh(point)
    assert point.status == PriceStatus.APPROVED and point.approved_by == EMAIL
    assert point.effective_from is None and point.effective_date_unknown is True
    assert "Geçerlilik tarihi bilinmiyor olarak onaylandı" in point.note
    assert "259,99 ₺" in client.get("/netflix").text  # fiyat sitede


def test_approve_needs_date_or_checkbox(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "netflix", "Temel")
    res = approve(client, csrf, point, effective_from="")
    assert res.status_code == 400 and "bilinmiyor" in res.text
    seeded.refresh(point)
    assert point.status == PriceStatus.PENDING


def test_approve_with_date_leaves_flag_off(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "netflix", "Temel")
    assert approve(client, csrf, point, effective_from="2026-12-01").status_code == 303
    seeded.refresh(point)
    assert point.effective_from == date(2026, 12, 1) and point.effective_date_unknown is False


# ---------- Sonradan tarih girme (Adım 13'te Wayback'ten) ----------


def approved_undated(client, seeded, admin, clock) -> tuple[str, PricePoint]:
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "netflix", "Temel")
    approve(client, csrf, point, effective_date_unknown="on")
    seeded.refresh(point)
    return csrf, point


def test_undated_list_and_set_date(client, seeded, admin, clock):
    csrf, point = approved_undated(client, seeded, admin, clock)
    page = client.get("/yonetim/tarihsiz").text
    assert "Netflix" in page and f'action="/yonetim/tarihsiz/{point.id}"' in page

    res = client.post(f"/yonetim/tarihsiz/{point.id}", data={
        "csrf_token": csrf, "effective_from": "2025-07-01", "note": "web.archive.org kopyası",
    }, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/yonetim/tarihsiz?mesaj=tarih-girildi"

    seeded.refresh(point)
    assert point.effective_from == date(2025, 7, 1) and point.effective_date_unknown is False
    assert point.amount == Decimal("259.99") and point.status == PriceStatus.APPROVED  # tutar değişmez
    assert "Geçerlilik tarihi girildi: 01.07.2025" in point.note and "web.archive.org" in point.note
    assert "Geçerlilik tarihi bilinmeyen onaylı fiyat yok" in client.get("/yonetim/tarihsiz").text


def test_date_cannot_be_after_observed_day(client, seeded, admin, clock):
    csrf, point = approved_undated(client, seeded, admin, clock)
    point.observed_at = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
    seeded.flush()
    res = client.post(f"/yonetim/tarihsiz/{point.id}", data={"csrf_token": csrf, "effective_from": "2026-11-02"})
    assert res.status_code == 400 and "01.11.2026" in res.text
    seeded.refresh(point)
    assert point.effective_date_unknown is True and point.effective_from is None


def test_date_only_for_undated_prices(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "netflix", "Temel")  # bekleyen kayıt
    res = client.post(f"/yonetim/tarihsiz/{point.id}", data={"csrf_token": csrf, "effective_from": "2025-01-01"})
    assert res.status_code == 400 and "zaten belli" in res.text
    seeded.refresh(point)
    assert point.status == PriceStatus.PENDING


def test_undated_requires_login_and_csrf(client, seeded, admin, clock):
    assert client.get("/yonetim/tarihsiz", follow_redirects=False).headers["location"] == "/yonetim/giris"
    _, point = approved_undated(client, seeded, admin, clock)
    res = client.post(f"/yonetim/tarihsiz/{point.id}", data={"csrf_token": "yanlis", "effective_from": "2025-01-01"})
    assert res.status_code == 403


@pytest.mark.parametrize("last_check, text", [
    (datetime(2026, 12, 4, 17, tzinfo=UTC), "5 Ara 2026"),  # bir gün önce eski fiyat görülmüştü
    (datetime(2026, 11, 20, 8, tzinfo=UTC), "Aralık 2026"),  # arada kontrol yok (Mac kapalı): gün kesin değil
])
def test_seen_day_is_exact_only_when_checked_the_day_before(client, seeded, admin, clock, last_check, text):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "netflix", "Temel")
    point.observed_at = datetime(2026, 12, 5, 8, tzinfo=UTC)
    seeded.add(CheckRun(service=point.plan.service, started_at=last_check, finished_at=last_check,
                        trigger=CheckTrigger.SCHEDULE, result=CheckResult.UNCHANGED))
    seeded.flush()
    assert 'value="2026-12-05"' in client.get(f"/yonetim/onay/{point.id}").text
    assert approve(client, csrf, point, effective_from="2026-12-05").status_code == 303
    seeded.refresh(point)
    assert change_label(point) == text
