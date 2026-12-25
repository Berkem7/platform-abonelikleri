"""seed.json'u veritabanına yükler.

Kullanım:
    python -m scripts.seed               # proje kökündeki seed.json
    python -m scripts.seed --dosya yol/seed.json

Kurallar:
- Tekrar çalıştırılabilir: var olan kayıtlar atlanır, sadece eksikler eklenir.
- Var olan kategori/servis/paket bilgileri GÜNCELLENMEZ (admin düzeltmeleri korunur).
- fiyat=null olan paketler için fiyat kaydı açılmaz.
- dogrulandi=true → approved (official_page), false → pending (manual, kaynak notu note'a).
- Aynı (paket, tutar, para birimi) fiyat kaydı hangi durumda olursa olsun varsa yenisi açılmaz;
  böylece reddedilen bir fiyat tekrar eklenmez.
"""

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import BASE_DIR
from app.db import SessionLocal
from app.models import Category, Plan, PricePoint, Service
from app.models.base import utcnow
from app.models.enums import PriceStatus, SourceType
from app.schemas.seed import SeedFile, SeedPlan, SeedService

DEFAULT_SEED_PATH = BASE_DIR / "seed.json"
SEED_APPROVER = "seed"


@dataclass
class Counts:
    added: int = 0
    existing: int = 0


@dataclass
class SeedReport:
    categories: Counts = field(default_factory=Counts)
    services: Counts = field(default_factory=Counts)
    extra_categories: Counts = field(default_factory=Counts)
    plans: Counts = field(default_factory=Counts)
    approved_prices: Counts = field(default_factory=Counts)
    pending_prices: Counts = field(default_factory=Counts)
    plans_without_price: int = 0

    def lines(self) -> list[str]:
        rows = [
            ("Kategori", self.categories),
            ("Servis", self.services),
            ("Ek kategori bağlantısı", self.extra_categories),
            ("Paket", self.plans),
            ("Onaylı fiyat (approved)", self.approved_prices),
            ("Onay bekleyen fiyat (pending)", self.pending_prices),
        ]
        out = [f"{label:<30} eklendi: {c.added:>3}   zaten vardı: {c.existing:>3}" for label, c in rows]
        out.append(f"{'Fiyatı bilinmeyen paket':<30} {self.plans_without_price:>3} (fiyat kaydı açılmadı)")
        return out


def load_seed(path: Path) -> SeedFile:
    """Dosyayı okur ve doğrular. Fiyatlar float'a hiç çevrilmeden Decimal okunur."""
    with path.open(encoding="utf-8") as f:
        raw = json.load(f, parse_float=Decimal)
    return SeedFile.model_validate(raw)


def run_seed(db: Session, data: SeedFile, now: datetime | None = None) -> SeedReport:
    """Veriyi oturuma yazar. commit() çağırmaz; işlemi çağıran yönetir."""
    now = now or utcnow()
    report = SeedReport()

    categories: dict[str, Category] = {}
    for order, seed_cat in enumerate(data.kategoriler):
        category = db.scalars(select(Category).where(Category.slug == seed_cat.slug)).one_or_none()
        if category is None:
            category = Category(
                slug=seed_cat.slug, name=seed_cat.name, color=seed_cat.color, sort_order=order
            )
            db.add(category)
            report.categories.added += 1
        else:
            report.categories.existing += 1
        categories[seed_cat.slug] = category
    db.flush()

    for seed_cat in data.kategoriler:
        for seed_svc in seed_cat.servisler:
            service = _get_or_create_service(db, seed_svc, categories[seed_cat.slug], report)
            _link_extra_categories(service, seed_svc, categories, report)
            for order, seed_plan in enumerate(seed_svc.paketler):
                plan = _get_or_create_plan(db, service, seed_plan, order, report)
                _add_price(db, service, plan, seed_plan, now, report)

    db.flush()
    return report


def _get_or_create_service(
    db: Session, seed_svc: SeedService, category: Category, report: SeedReport
) -> Service:
    service = db.scalars(select(Service).where(Service.slug == seed_svc.slug)).one_or_none()
    if service is not None:
        report.services.existing += 1
        return service
    service = Service(
        category=category,
        slug=seed_svc.slug,
        name=seed_svc.name,
        initials=seed_svc.initials,
        official_url=seed_svc.official_url,
        notes=seed_svc.not_,  # ikincil kaynak bilgisi içerebilir: sadece admin panelinde gösterilir
    )
    db.add(service)
    db.flush()
    report.services.added += 1
    return service


def _link_extra_categories(
    service: Service, seed_svc: SeedService, categories: dict[str, Category], report: SeedReport
) -> None:
    for slug in seed_svc.ek_kategoriler:
        extra = categories[slug]
        if extra in service.extra_categories:
            report.extra_categories.existing += 1
        else:
            service.extra_categories.append(extra)
            report.extra_categories.added += 1


def _get_or_create_plan(
    db: Session, service: Service, seed_plan: SeedPlan, order: int, report: SeedReport
) -> Plan:
    plan = db.scalars(
        select(Plan).where(
            Plan.service_id == service.id,
            Plan.name == seed_plan.name,
            Plan.period == seed_plan.period,
            Plan.channel == seed_plan.channel,
        )
    ).one_or_none()
    if plan is not None:
        report.plans.existing += 1
        return plan
    plan = Plan(
        service=service,
        name=seed_plan.name,
        period=seed_plan.period,
        channel=seed_plan.channel,
        currency=seed_plan.currency,
        notes=seed_plan.not_,
        public_note=seed_plan.dipnot,
        manual_check=seed_plan.elle_bakilir,
        source_url=seed_plan.kaynak_url,
        sort_order=order,
    )
    db.add(plan)
    db.flush()
    report.plans.added += 1
    return plan


def _add_price(
    db: Session, service: Service, plan: Plan, seed_plan: SeedPlan, now: datetime, report: SeedReport
) -> None:
    if seed_plan.fiyat is None:
        report.plans_without_price += 1
        return

    counts = report.approved_prices if seed_plan.dogrulandi else report.pending_prices
    exists = db.scalars(
        select(PricePoint.id).where(
            PricePoint.plan_id == plan.id,
            PricePoint.amount == seed_plan.fiyat,
            PricePoint.currency == seed_plan.currency,
        )
    ).first()
    if exists is not None:
        counts.existing += 1
        return

    if seed_plan.dogrulandi:
        point = PricePoint(
            plan=plan,
            amount=seed_plan.fiyat,
            currency=seed_plan.currency,
            effective_from=None,  # referans_tarih fiyata bakılan gündür, zammın başladığı gün değil
            effective_date_unknown=True,
            observed_at=now,
            status=PriceStatus.APPROVED,
            source_type=SourceType.OFFICIAL_PAGE,
            source_url=plan.source_url or service.official_url,
            approved_by=SEED_APPROVER,
            approved_at=now,
            note=_note(seed_plan),
        )
    else:
        # İkincil kaynaktan gelen fiyat: yayınlanmaz, admin resmi sayfadan doğrular
        point = PricePoint(
            plan=plan,
            amount=seed_plan.fiyat,
            currency=seed_plan.currency,
            effective_from=None,
            observed_at=now,
            status=PriceStatus.PENDING,
            source_type=SourceType.MANUAL,
            source_url=None,
            note=_note(seed_plan),
        )
    db.add(point)
    counts.added += 1


def _note(seed_plan: SeedPlan) -> str | None:
    if seed_plan.referans_kaynak is None:
        return None
    seen = f", bakıldığı tarih {seed_plan.referans_tarih}" if seed_plan.referans_tarih else ""
    return f"seed.json referans: {seed_plan.referans_kaynak}{seen}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="seed.json'u veritabanına yükler.")
    parser.add_argument("--dosya", type=Path, default=DEFAULT_SEED_PATH, help="seed dosyasının yolu")
    args = parser.parse_args(argv)

    try:
        data = load_seed(args.dosya)
    except FileNotFoundError:
        print(f"Dosya bulunamadı: {args.dosya}", file=sys.stderr)
        return 1
    except (json.JSONDecodeError, ValidationError) as exc:
        print(f"seed dosyası geçersiz, hiçbir şey yazılmadı:\n{exc}", file=sys.stderr)
        return 1

    # Tek işlem: hata olursa hiçbir şey yazılmaz
    with SessionLocal() as db, db.begin():
        # Hangi veritabanına yazıldığı çıktıda açıkça görünsün
        database = db.get_bind().engine.url.database
        report = run_seed(db, data)

    print(f"Veritabanı: {database}")
    print(f"Yüklendi: {args.dosya}")
    for line in report.lines():
        print("  " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
