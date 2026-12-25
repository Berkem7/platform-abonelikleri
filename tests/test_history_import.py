"""Arşivden eski fiyat ekleme, değişim tarihleri ve Trendyol Plus okuyucusu."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.evidence import read_text
from app.fetchers import get_fetcher
from app.fetchers.base import ParseError, PlanSpec, run_fetcher
from app.models import AlertSubscription, Announcement
from app.models.enums import Period, SourceType
from app.services.history_import import apply, prepare
from app.services.pricing import chart_series, load_summaries
from tests.factories import add_price, make_plan, make_service
from tests.test_admin import client, clock, fresh_limiter  # noqa: F401
from tests.test_fetchers import FakeSite, fixture

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
TODAY = NOW.date()


class Reader:


    plans = (PlanSpec(key="m", name="Bireysel", period=Period.MONTHLY),)


def copies(*pairs):
    return [{"page": 0, "copies": [{"ts": day.replace("-", "") + "000000", "url": f"https://web.archive.org/web/{day}/x",
                                    "prices": {"m": amount} if amount else {}} for day, amount in pairs]}]


@pytest.fixture
def plan(db):
    plan = make_plan(db, make_service(db, "Netflix", slug="netflix"))
    point = add_price(db, plan, "200", None)
    point.effective_date_unknown, point.observed_at = True, datetime(2026, 12, 5, tzinfo=UTC)
    db.flush()
    return plan


def load(db, plan, *pairs):
    [item] = prepare(db, plan.service, Reader, copies(*pairs), TODAY)
    if not item.problems:
        apply(db, item, "admin@example.com", NOW)
        db.expire_all()
    return item


def test_old_prices_are_added_and_current_gets_latest_date(db, plan):
    load(db, plan, ("2025-01-10", "100"), ("2025-03-01", "100"), ("2025-04-01", None), ("2026-02-01", "150"), ("2026-05-20", "150"),
         ("2026-06-03", "200"), ("2026-11-01", "200"))
    [summary] = load_summaries(db, TODAY)
    [prices] = summary.plans
    assert [(str(p.amount), p.effective_from, p.old_price_seen_on, p.date_is_latest) for p in prices.history] == [
        ("100.00", date(2025, 1, 10), None, True), ("150.00", date(2026, 2, 1), date(2025, 3, 1), True),
        ("200.00", date(2026, 6, 3), date(2026, 5, 20), True)]
    assert prices.history[0].source_type == SourceType.ARCHIVE and prices.current.source_type != SourceType.ARCHIVE
    assert len(prices.increases) == 2 and len(chart_series(summary, TODAY)[0]["points"]) == 4
    # 1 yıl önce (22.12.2025) hangi fiyatın geçerli olduğu bilinmiyor: 100 en son Mart 2025'te, 150 ilk Şubat 2026'da görüldü
    assert summary.yearly_change is None


def test_yearly_change_is_shown_when_old_price_was_seen_a_year_ago(db, plan):
    load(db, plan, ("2025-01-10", "160"), ("2026-01-05", "160"), ("2026-02-01", "200"))
    [summary] = load_summaries(db, TODAY)
    assert summary.yearly_change == Decimal("25.0")


@pytest.mark.parametrize("pairs, text", [
    ((("2025-01-01", "200"), ("2025-02-01", "150"), ("2025-03-01", "200")), "gidip geri"),
    ((("2025-01-01", "250"),), "düşüş"),
    ((("2025-01-01", "100"),), "büyük artış"),
])
def test_doubtful_history_is_not_added(db, plan, pairs, text):
    item = load(db, plan, *pairs)
    assert any(text in p for p in item.problems) and len(plan.price_points) == 1


def test_lasting_price_cut_is_added_but_is_not_an_increase(client, db, plan):  # noqa: F811
    item = load(db, plan, ("2025-01-01", "150"), ("2025-04-01", "150"), ("2025-11-29", "300"), ("2026-04-12", "300"),
                ("2026-05-12", "200"), ("2026-10-30", "200"))
    [prices] = load_summaries(db, TODAY)[0].plans
    assert item.problems == [] and [str(p.amount) for p in prices.history] == ["150.00", "300.00", "200.00"]
    assert [str(i.new.amount) for i in prices.increases] == ["300.00"]
    html = client.get("/netflix").text
    offer = html[html.index('<li class="offer-cell">') : html.index("</dl>")]
    assert '<span class="badge badge-neutral">-%33,3</span>' in offer and "Mayıs 2026" in offer and "+%" not in offer


def test_big_increase_needs_both_prices_to_be_seen_for_weeks(db, plan):
    item = load(db, plan, ("2025-01-01", "110"), ("2025-06-01", "110"), ("2025-09-01", "200"), ("2026-01-01", "200"))
    assert item.problems == [] and load_summaries(db, TODAY)[0].last_increase.pct == Decimal("81.8")


def test_current_not_in_archive_is_dated_only_when_gap_is_short(db, plan):
    load(db, plan, ("2026-10-01", "150"))
    [current] = [p for p in plan.price_points if p.amount == 200]
    assert current.effective_from == date(2026, 12, 5) and current.old_price_seen_on == date(2026, 10, 1)


def test_current_stays_undated_after_long_gap(db, plan):
    load(db, plan, ("2026-05-01", "150"))
    [current] = [p for p in plan.price_points if p.amount == 200]
    assert current.effective_date_unknown and load_summaries(db, TODAY)[0].last_increase is None


def test_import_twice_adds_nothing_new(db, plan):
    for _ in range(2):
        load(db, plan, ("2026-10-01", "150"), ("2026-11-01", "200"))
    assert len(plan.price_points) == 2


def test_wrong_known_date_is_corrected(db, plan):
    current = plan.price_points[0]
    current.effective_date_unknown, current.effective_from = False, date(2026, 9, 29)
    load(db, plan, ("2026-07-17", "150"), ("2026-09-20", "200"))
    assert (current.effective_from, current.date_is_latest, current.old_price_seen_on) == (date(2026, 9, 20), True, date(2026, 7, 17))
    assert "önce 29.09.2026 yazıyordu" in current.note


def test_correct_known_date_is_kept(db, plan):
    current = plan.price_points[0]
    current.effective_date_unknown, current.effective_from = False, date(2026, 9, 1)
    load(db, plan, ("2026-07-17", "150"), ("2026-09-20", "200"))
    assert current.effective_from == date(2026, 9, 1) and not current.date_is_latest


def test_second_import_moves_dates_back_instead_of_duplicating(db, plan):
    load(db, plan, ("2026-02-01", "150"), ("2026-06-03", "200"))
    load(db, plan, ("2025-01-10", "100"), ("2025-11-11", "150"), ("2026-02-01", "150"), ("2026-06-03", "200"))
    [summary] = load_summaries(db, TODAY)
    assert [(str(p.amount), p.effective_from, p.old_price_seen_on) for p in summary.plans[0].history] == [
        ("100.00", date(2025, 1, 10), None), ("150.00", date(2025, 11, 11), date(2025, 1, 10)), ("200.00", date(2026, 6, 3), date(2026, 2, 1))]


def test_undated_increase_replaces_older_dated_one(client, db, plan):  # noqa: F811
    load(db, plan, ("2025-07-22", "100"), ("2025-12-22", "125"))  # 125 → 200 ne zaman oldu bilinmiyor
    [summary] = load_summaries(db, TODAY)
    [prices] = summary.plans
    assert prices.last_increase is None and summary.last_increase is None and prices.undated_increase == Decimal("60.0")
    assert len(prices.increases) == 1  # eski zam "Son zamlar" listesinde kalır
    html = client.get("/netflix").text
    assert "+%60,0" in html and "Aralık 2026" in html and "Ara 2025–" not in html and "+%25,0" not in html


def test_pages_show_single_month_when_day_is_unknown(client, db, plan):  # noqa: F811
    load(db, plan, ("2025-01-10", "150"), ("2026-06-03", "200"))
    for path in ("/", "/zamlar", "/netflix", f"/kategori/{plan.service.category.slug}", "/karsilastir?s=netflix"):
        res = client.get(path)
        assert res.status_code == 200
        if path != "/karsilastir?s=netflix":
            assert "Haziran 2026" in res.text and "Oca 2025–" not in res.text, path
        assert "en geç" not in res.text.lower(), path


def test_addon_is_not_the_cheapest_plan(db, plan):
    from app.services.compare import cheapest_cell, top_plan_cell
    add_price(db, make_plan(db, plan.service, "Reklamsız Prime Video eklentisi"), "59.90", date(2026, 1, 1))
    [summary] = load_summaries(db, TODAY)
    assert summary.headline.plan.id == plan.id == cheapest_cell(summary).plan.id == top_plan_cell(summary).plan.id


# ---------- Yaklaşan zamlar kaldırıldı (24 Aralık 2026) ----------


def test_there_is_no_upcoming_section(client, db, plan):  # noqa: F811
    db.add(Announcement(plan=plan, new_amount=Decimal("250"), effective_date=date(2099, 1, 5), source_url="https://example.com/d"))
    db.flush()
    for path in ("/", "/zamlar"):
        text = client.get(path).text
        assert "Yaklaşan zamlar" not in text and "250,00 ₺" not in text


# ---------- Trendyol Plus ----------


def trendyol_site(terms):
    return FakeSite([(200, fixture("trendyol_plus.html")), (200, terms)])


def test_trendyol_plus_reads_regular_price_not_first_month(tmp_path):
    terms = '"Shell":"75 TL değerinde",' + fixture("trendyol_plus_yazilar.txt")
    report = run_fetcher(get_fetcher("trendyol-plus"), trendyol_site(terms).client([]), {}, tmp_path)
    assert report.error is None
    [check] = report.checks
    assert check.result.amount == Decimal("75.00") and check.result.page_url == "https://ty-plus.trendyol.com/"
    saved = read_text(tmp_path, report.evidence_for(check.result.page_url))
    assert "sonraki aylarda 75 TL" in saved and "Shell" not in saved


def test_trendyol_plus_conflict_or_missing_text_is_not_guessed(tmp_path):
    good = fixture("trendyol_plus_yazilar.txt")
    for bad in ("", good.replace("sonraki aylarda 75 TL", "sonraki aylarda 95 TL"), good.replace("aylık 75 TL", "aylık")):
        report = run_fetcher(get_fetcher("trendyol-plus"), trendyol_site(bad).client([]), {}, tmp_path)
        assert isinstance(report.error, ParseError)


def test_subscribers_are_not_mailed_for_old_prices(db, plan):
    from app.models import AlertDelivery
    db.add(AlertSubscription(email="a@example.com", service=plan.service, confirmed_at=NOW))
    load(db, plan, ("2025-01-10", "150"), ("2026-06-03", "200"))
    assert db.query(AlertDelivery).count() == 0
