"""Testlerde kısa yoldan kategori/servis/paket/fiyat oluşturma."""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import Category, Plan, PricePoint, Service
from app.models.enums import Channel, Currency, Period, PriceStatus, SourceType

_counter = 0


def _next() -> int:
    global _counter
    _counter += 1
    return _counter


def make_category(db: Session, name: str = "Müzik", color: str = "#FBBF24") -> Category:
    n = _next()
    category = Category(slug=f"kat-{n}", name=name, color=color, sort_order=n)
    db.add(category)
    db.flush()
    return category


def make_service(db: Session, name: str = "Servis", category: Category | None = None, **kw) -> Service:
    n = _next()
    service = Service(
        category=category or make_category(db),
        slug=kw.pop("slug", f"servis-{n}"),
        name=name,
        initials=kw.pop("initials", name[:2]),
        official_url=kw.pop("official_url", "https://example.com/tr"),
        **kw,
    )
    db.add(service)
    db.flush()
    return service


def make_plan(
    db: Session,
    service: Service,
    name: str = "Bireysel",
    period: Period = Period.MONTHLY,
    channel: Channel = Channel.WEB,
    currency: Currency = Currency.TRY,
    **kw,
) -> Plan:
    plan = Plan(service=service, name=name, period=period, channel=channel, currency=currency, **kw)
    db.add(plan)
    db.flush()
    return plan


def add_price(
    db: Session,
    plan: Plan,
    amount: str,
    effective_from: date | None,
    status: PriceStatus = PriceStatus.APPROVED,
    currency: Currency | None = None,
) -> PricePoint:
    point = PricePoint(
        plan=plan,
        amount=Decimal(amount),
        currency=currency or plan.currency,
        effective_from=effective_from,
        observed_at=datetime(2026, 1, 1, tzinfo=UTC),
        status=status,
        source_type=SourceType.OFFICIAL_PAGE,
        source_url="https://example.com/tr",
    )
    db.add(point)
    db.flush()
    return point
