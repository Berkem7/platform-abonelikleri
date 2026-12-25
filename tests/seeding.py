"""Başlangıç verisini, geçerlilik tarihi bilinen onaylı fiyatlarla yükler.

seed.json başlangıç tarihi yazmaz (referans_tarih fiyata bakılan gündür). Tarih gösterimini ve
fiyat karşılaştırmasını deneyen testler bu sabit örnek tarihleri kullanır.
"""

from datetime import UTC, date, datetime

from sqlalchemy import select

from app.models import Plan, PricePoint, Service
from app.models.enums import PriceStatus
from scripts.seed import DEFAULT_SEED_PATH, load_seed, run_seed

DATES = {"icloud-plus": date(2026, 9, 29), "microsoft-365": date(2026, 12, 1)}


def seed_with_dates(db):
    run_seed(db, load_seed(DEFAULT_SEED_PATH), now=datetime(2026, 12, 4, 9, 0, tzinfo=UTC))
    for slug, day in DATES.items():
        for point in db.scalars(select(PricePoint).join(Plan).join(Service).where(
                Service.slug == slug, PricePoint.status == PriceStatus.APPROVED)):
            point.effective_from, point.effective_date_unknown = day, False
    db.flush()
