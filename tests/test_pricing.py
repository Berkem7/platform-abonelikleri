"""app/services/pricing.py: güncel fiyat, zam, 1 yıllık değişim, kart fiyatı ve sıralama."""

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.enums import Channel, Currency, Period, PriceStatus
from app.services.pricing import SortMode, latest_increases, load_summaries, sort_summaries
from tests.factories import add_price, make_plan, make_service

TODAY = date(2026, 12, 5)


def summary_of(db: Session, service):
    return next(s for s in load_summaries(db, TODAY) if s.service.id == service.id)


def test_current_price_ignores_pending_rejected_and_future(db: Session):
    service = make_service(db)
    plan = make_plan(db, service)
    add_price(db, plan, "100.00", date(2026, 1, 1))
    add_price(db, plan, "150.00", date(2026, 6, 1), status=PriceStatus.PENDING)
    add_price(db, plan, "160.00", date(2026, 7, 1), status=PriceStatus.REJECTED)
    add_price(db, plan, "200.00", date(2027, 1, 1))  # onaylı ama henüz yürürlükte değil

    s = summary_of(db, service)
    assert s.headline.current.amount == Decimal("100.00")
    assert [p.amount for p in s.headline.history] == [Decimal("100.00")]
    assert s.last_increase is None


def test_service_with_only_pending_prices_has_no_headline(db: Session):
    service = make_service(db)
    plan = make_plan(db, service)
    add_price(db, plan, "99.99", None, status=PriceStatus.PENDING)

    s = summary_of(db, service)
    assert s.headline is None
    assert s.last_change is None
    assert s.yearly_change is None


def test_increase_and_last_change(db: Session):
    service = make_service(db)
    plan = make_plan(db, service)
    add_price(db, plan, "100.00", date(2025, 3, 1))
    add_price(db, plan, "100.00", date(2025, 9, 1))  # aynı fiyat tekrar onaylanmış: zam değil
    add_price(db, plan, "125.00", date(2026, 4, 1))

    s = summary_of(db, service)
    inc = s.last_increase
    assert inc.old.amount == Decimal("100.00")
    assert inc.new.amount == Decimal("125.00")
    assert inc.pct == Decimal("25.0")
    assert inc.date == date(2026, 4, 1)
    assert s.last_change == date(2026, 4, 1)
    assert len(s.plans[0].increases) == 1


def test_price_decrease_is_not_an_increase(db: Session):
    service = make_service(db)
    plan = make_plan(db, service)
    add_price(db, plan, "120.00", date(2025, 1, 1))
    add_price(db, plan, "100.00", date(2026, 1, 1))

    s = summary_of(db, service)
    assert s.last_increase is None
    assert s.yearly_change == Decimal("-16.7")


def test_yearly_change_uses_price_valid_one_year_ago(db: Session):
    service = make_service(db)
    plan = make_plan(db, service)
    add_price(db, plan, "80.00", date(2025, 1, 1))
    add_price(db, plan, "100.00", date(2025, 11, 1))  # 5 Aralık 2025'te geçerli olan bu
    add_price(db, plan, "130.00", date(2026, 10, 1))

    assert summary_of(db, service).yearly_change == Decimal("30.0")


def test_yearly_change_is_none_without_year_old_price(db: Session):
    service = make_service(db)
    plan = make_plan(db, service)
    add_price(db, plan, "100.00", date(2026, 3, 1))

    assert summary_of(db, service).yearly_change is None


def test_yearly_change_is_zero_when_price_unchanged(db: Session):
    service = make_service(db)
    plan = make_plan(db, service)
    add_price(db, plan, "100.00", date(2024, 1, 1))

    assert summary_of(db, service).yearly_change == Decimal("0.0")


def test_headline_prefers_cheapest_monthly_try(db: Session):
    service = make_service(db)
    yearly = make_plan(db, service, "Bireysel", period=Period.YEARLY)
    family = make_plan(db, service, "Aile")
    student = make_plan(db, service, "Öğrenci")
    app_store = make_plan(db, service, "Bireysel", channel=Channel.APP_STORE)
    usd = make_plan(db, service, "Pro", channel=Channel.WEB, currency=Currency.USD)
    add_price(db, yearly, "500.00", date(2026, 1, 1))  # aylık eşdeğeri daha ucuz ama yıllık
    add_price(db, family, "200.00", date(2026, 1, 1))
    add_price(db, student, "60.00", date(2026, 1, 1))
    add_price(db, app_store, "80.00", date(2026, 1, 1))
    add_price(db, usd, "5.00", date(2026, 1, 1))  # dolar: TL'den sonra gelir

    assert summary_of(db, service).headline.plan.id == student.id


def test_cheapest_monthly_label_needs_a_clear_winner(db: Session):
    service = make_service(db)
    student, family = make_plan(db, service, "Öğrenci"), make_plan(db, service, "Aile")
    add_price(db, make_plan(db, service, "Bireysel", period=Period.YEARLY), "50.00", date(2026, 1, 1))  # yıllık karışmaz
    add_price(db, student, "60.00", date(2026, 1, 1))
    assert summary_of(db, service).cheapest_monthly(None) is None  # karşılaştıracak başka aylık fiyat yok
    price = add_price(db, family, "200.00", date(2026, 1, 1))
    assert summary_of(db, service).cheapest_monthly(None).plan.id == student.id
    price.amount = Decimal("60.00")
    db.flush()
    assert summary_of(db, service).cheapest_monthly(None) is None  # aynı fiyat: tek "en ucuz" yok


def test_cheapest_monthly_label_compares_dollars_with_the_daily_rate(db: Session):
    service = make_service(db)
    lira = make_plan(db, service, "Pro", channel=Channel.APP_STORE)
    dollar = make_plan(db, service, "Pro", channel=Channel.WEB, currency=Currency.USD)
    add_price(db, lira, "999.99", date(2026, 1, 1))
    add_price(db, dollar, "20.00", date(2026, 1, 1), currency=Currency.USD)
    summary = summary_of(db, service)
    assert summary.cheapest_monthly(Decimal("51.4918")).plan.id == lira.id  # 20 $ = 1.029,84 ₺
    assert summary.cheapest_monthly(Decimal("45.0000")).plan.id == dollar.id  # 20 $ = 900 ₺
    assert summary.cheapest_monthly(None) is None  # kur bilinmiyorsa tahmin edilmez


def test_headline_falls_back_to_yearly(db: Session):
    service = make_service(db)
    plan = make_plan(db, service, "Bireysel", period=Period.YEARLY)
    add_price(db, plan, "999.00", date(2026, 1, 1))

    headline = summary_of(db, service).headline
    assert headline.plan.id == plan.id
    assert headline.plan.period == Period.YEARLY


def test_inactive_plans_and_services_are_excluded(db: Session):
    service = make_service(db)
    inactive_plan = make_plan(db, service, "Eski", is_active=False)
    add_price(db, inactive_plan, "10.00", date(2026, 1, 1))
    hidden = make_service(db, is_active=False)
    add_price(db, make_plan(db, hidden), "10.00", date(2026, 1, 1))

    summaries = load_summaries(db, TODAY)
    assert hidden.id not in {s.service.id for s in summaries}
    assert summary_of(db, service).headline is None


def _three_services(db: Session):
    """A: 1 yılda %50 artan, en son zam 2026-10. Ç: en ucuz, zam 2026-03. Z: fiyatı yok."""
    a = make_service(db, "Alfa")
    plan_a = make_plan(db, a)
    add_price(db, plan_a, "100.00", date(2025, 1, 1))
    add_price(db, plan_a, "150.00", date(2026, 10, 1))

    c = make_service(db, "Çay")
    plan_c = make_plan(db, c)
    add_price(db, plan_c, "40.00", date(2026, 1, 1))
    add_price(db, plan_c, "50.00", date(2026, 3, 1))

    z = make_service(db, "Zeta")
    make_plan(db, z)
    return a, c, z


def _order(db: Session, mode: SortMode, ids: set[int]) -> list[str]:
    result = sort_summaries(load_summaries(db, TODAY), mode)
    return [s.service.name for s in result if s.service.id in ids]


def test_sort_modes(db: Session):
    a, c, z = _three_services(db)
    ids = {a.id, c.id, z.id}
    assert _order(db, SortMode.LAST_INCREASE, ids) == ["Alfa", "Çay", "Zeta"]
    assert _order(db, SortMode.CHEAPEST, ids) == ["Çay", "Alfa", "Zeta"]
    # Çay'ın 1 yıl önceki fiyatı yok → değeri yok, Zeta ile birlikte alfabetik sonda
    assert _order(db, SortMode.YEARLY_INCREASE, ids) == ["Alfa", "Çay", "Zeta"]


def test_cheapest_sort_compares_yearly_as_monthly_equivalent(db: Session):
    yearly = make_service(db, "Yıllık")
    add_price(db, make_plan(db, yearly, period=Period.YEARLY), "600.00", date(2026, 1, 1))  # 50/ay
    monthly = make_service(db, "Aylık")
    add_price(db, make_plan(db, monthly), "60.00", date(2026, 1, 1))

    assert _order(db, SortMode.CHEAPEST, {yearly.id, monthly.id}) == ["Yıllık", "Aylık"]


def test_sort_mode_parse_defaults_to_last_increase():
    assert SortMode.parse("en-ucuz") is SortMode.CHEAPEST
    assert SortMode.parse("yanlis") is SortMode.LAST_INCREASE
    assert SortMode.parse(None) is SortMode.LAST_INCREASE


def test_latest_increases_returns_newest_three(db: Session):
    services = []
    for month in (2, 5, 8, 11):
        s = make_service(db, f"S{month}")
        plan = make_plan(db, s)
        add_price(db, plan, "10.00", date(2025, 1, 1))
        add_price(db, plan, "12.00", date(2026, month, 1))
        services.append(s)

    latest = latest_increases(load_summaries(db, TODAY))
    assert [s.service.name for s in latest] == ["S11", "S8", "S5"]


def test_previous_skips_same_amount_and_last_increase(db: Session):
    service = make_service(db)
    plan = make_plan(db, service)
    add_price(db, plan, "80.00", date(2024, 1, 1))
    add_price(db, plan, "100.00", date(2025, 1, 1))
    add_price(db, plan, "100.00", date(2025, 6, 1))  # aynı tutar tekrar onaylanmış
    add_price(db, plan, "90.00", date(2026, 1, 1))  # indirim

    pp = summary_of(db, service).plans[0]
    assert pp.current.amount == Decimal("90.00")
    assert pp.previous.amount == Decimal("100.00")
    assert pp.current_since == date(2026, 1, 1)
    # Son zam, sonraki indirime rağmen 2025'teki 80 → 100 artışı
    assert pp.last_increase.pct == Decimal("25.0")
    assert pp.last_increase.date == date(2025, 1, 1)


def test_latest_change_is_newest_across_plans(db: Session):
    service = make_service(db)
    cheap = make_plan(db, service, "Ucuz")
    other = make_plan(db, service, "Pahalı")
    add_price(db, cheap, "10.00", date(2026, 2, 1))
    add_price(db, other, "90.00", date(2026, 9, 1))

    s = summary_of(db, service)
    assert s.last_change == date(2026, 2, 1)  # kart: gösterilen (en ucuz) paketin tarihi
    assert s.latest_change == date(2026, 9, 1)  # servis sayfası: en yeni değişim


def test_load_summaries_by_category_includes_extra_categories(db: Session):
    main_service = make_service(db, "Ana")
    other = make_service(db, "Ek")
    other.extra_categories.append(main_service.category)
    make_service(db, "Başka")
    db.flush()

    names = {s.service.name for s in load_summaries(db, TODAY, category_id=main_service.category_id)}
    assert names == {"Ana", "Ek"}
