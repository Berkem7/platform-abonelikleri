"""Modellerin veritabanında doğru saklanıp okunduğunu doğrular."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from app.models import Category, Plan, PricePoint, Service
from app.models.enums import Channel, CheckMode, Currency, Period, PriceStatus, SourceType


@pytest.fixture
def plan(db: Session) -> Plan:
    category = Category(slug="test-kategori", name="Dizi & Film", color="#F472B6")
    service = Service(category=category, slug="test-servis", name="Test Servis", initials="TS")
    plan = Plan(
        service=service,
        name="Öğrenci",
        period=Period.MONTHLY,
        channel=Channel.WEB,
        currency=Currency.TRY,
    )
    db.add(plan)
    db.commit()
    return plan


def test_service_defaults(plan: Plan):
    assert plan.service.is_active is True
    assert plan.service.check_mode is CheckMode.AUTO
    assert plan.is_active is True


def test_price_is_stored_as_exact_decimal(db: Session, plan: Plan):
    observed = datetime(2026, 12, 5, 6, 0, tzinfo=UTC)
    db.add(
        PricePoint(
            plan=plan,
            amount=Decimal("1299.99"),
            currency=Currency.TRY,
            effective_from=date(2026, 12, 1),
            observed_at=observed,
            source_type=SourceType.OFFICIAL_PAGE,
        )
    )
    db.commit()
    db.expire_all()

    point = db.scalars(select(PricePoint).where(PricePoint.plan_id == plan.id)).one()
    assert point.amount == Decimal("1299.99")
    assert isinstance(point.amount, Decimal)
    assert point.status is PriceStatus.PENDING  # varsayılan: onay bekliyor
    assert point.observed_at == observed
    assert point.observed_at.tzinfo is UTC


def test_turkish_text_roundtrip(db: Session, plan: Plan):
    db.expire_all()
    loaded = db.get(Plan, plan.id)
    assert loaded.name == "Öğrenci"
    assert loaded.service.category.name == "Dizi & Film"


def test_naive_datetime_is_rejected(db: Session, plan: Plan):
    db.add(
        PricePoint(
            plan=plan,
            amount=Decimal("10.00"),
            currency=Currency.TRY,
            observed_at=datetime(2026, 12, 5, 9, 0),  # saat dilimi yok
            source_type=SourceType.MANUAL,
        )
    )
    with pytest.raises(StatementError, match="Saat dilimi"):
        db.flush()


def test_service_slug_is_unique(db: Session, plan: Plan):
    db.add(Service(category=plan.service.category, slug="test-servis", name="Kopya", initials="K"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_plan_unique_per_service_name_period_channel(db: Session, plan: Plan):
    # Aynı paket adı farklı kanalda olabilir
    db.add(
        Plan(
            service=plan.service,
            name="Öğrenci",
            period=Period.MONTHLY,
            channel=Channel.APP_STORE,
            currency=Currency.TRY,
        )
    )
    db.flush()

    # Ama aynı kanal + dönemde ikinci kez olamaz
    db.add(
        Plan(
            service=plan.service,
            name="Öğrenci",
            period=Period.MONTHLY,
            channel=Channel.WEB,
            currency=Currency.TRY,
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


def test_service_extra_categories(db: Session, plan: Plan):
    extra = Category(slug="e-ticaret-test", name="E-ticaret", color="#FB923C")
    plan.service.extra_categories.append(extra)
    db.commit()
    db.expire_all()

    service = db.get(Service, plan.service.id)
    assert [c.slug for c in service.extra_categories] == ["e-ticaret-test"]
