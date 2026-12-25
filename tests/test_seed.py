"""scripts/seed.py: seed.json'un veritabanına doğru ve tekrarsız yüklenmesi."""

import copy
import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Category, Plan, PricePoint, Service, service_extra_categories
from app.models.enums import Channel, Period, PriceStatus, SourceType
from app.schemas.seed import SeedFile
from scripts.seed import DEFAULT_SEED_PATH, load_seed, main, run_seed

NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def raw_seed() -> dict:
    with DEFAULT_SEED_PATH.open(encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(scope="module")
def seed_data() -> SeedFile:
    return load_seed(DEFAULT_SEED_PATH)


def count(db: Session, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where))


def price_points_of(db: Session, service_slug: str, plan_name: str, period=Period.MONTHLY,
                    channel=Channel.WEB) -> list[PricePoint]:
    return list(
        db.scalars(
            select(PricePoint)
            .join(Plan)
            .join(Service)
            .where(
                Service.slug == service_slug,
                Plan.name == plan_name,
                Plan.period == period,
                Plan.channel == channel,
            )
        )
    )


def test_counts_match_seed_file(db: Session, seed_data: SeedFile):
    report = run_seed(db, seed_data, now=NOW)

    assert count(db, Category) == 13
    assert count(db, Service) == 85
    assert count(db, Plan) == 267
    assert report.services.added == 85
    assert count(db, PricePoint, PricePoint.status == PriceStatus.APPROVED) == 13
    assert count(db, PricePoint, PricePoint.status == PriceStatus.PENDING) == 43
    assert count(db, PricePoint) == 56
    assert report.plans_without_price == 211


def test_running_twice_does_not_duplicate(db: Session, seed_data: SeedFile):
    run_seed(db, seed_data, now=NOW)
    db.commit()
    second = run_seed(db, seed_data, now=NOW)

    assert count(db, Category) == 13
    assert count(db, Service) == 85
    assert count(db, Plan) == 267
    assert count(db, PricePoint) == 56
    assert count(db, service_extra_categories) == 6
    assert second.categories.added == second.services.added == second.plans.added == 0
    assert second.approved_prices.added == second.pending_prices.added == 0
    assert second.approved_prices.existing == 13
    assert second.pending_prices.existing == 43


def test_null_prices_create_no_price_point(db: Session, seed_data: SeedFile):
    run_seed(db, seed_data, now=NOW)
    assert price_points_of(db, "exxen", "Reklamlı") == []
    plans_without_price = db.scalar(
        select(func.count()).select_from(Plan).where(~Plan.price_points.any())
    )
    assert plans_without_price == 211


def test_student_packages_have_a_footnote_and_no_invented_price(db: Session, seed_data: SeedFile):
    run_seed(db, seed_data, now=NOW)
    plans = {p.name: p for p in db.scalars(select(Plan).where(Plan.manual_check.is_(True)))}
    assert set(plans) == {"Google AI Pro Öğrenci", "Google AI Pro + YouTube Premium Öğrenci"}
    assert plans["Google AI Pro Öğrenci"].public_note.startswith("+ YT Lite ·")
    assert plans["Google AI Pro + YouTube Premium Öğrenci"].public_note.startswith("+ YT Premium ·")
    for plan in plans.values():
        assert "en fazla 4 yıl" in plan.public_note and plan.source_url.startswith("https://one.google.com/") and plan.price_points == []


def test_amounts_are_exact_decimals(db: Session, seed_data: SeedFile):
    run_seed(db, seed_data, now=NOW)
    db.expire_all()

    [disney] = price_points_of(db, "disney-plus", "Reklamlı")
    assert disney.amount == Decimal("249.90")
    [icloud] = price_points_of(db, "icloud-plus", "12 TB")
    assert icloud.amount == Decimal("3399.99")
    [m365] = price_points_of(db, "microsoft-365", "Premium", period=Period.YEARLY)
    assert m365.amount == Decimal("7199.99")


def test_verified_prices_are_approved_with_official_source(db: Session, seed_data: SeedFile):
    run_seed(db, seed_data, now=NOW)

    [icloud] = price_points_of(db, "icloud-plus", "50 GB")
    assert icloud.status is PriceStatus.APPROVED
    assert icloud.source_type is SourceType.OFFICIAL_PAGE
    assert icloud.source_url == "https://support.apple.com/tr-tr/108047"
    # referans_tarih fiyata bakılan gündür: geçerlilik tarihi sayılmaz, notta kalır
    assert icloud.effective_from is None and icloud.effective_date_unknown
    assert icloud.note.endswith("bakıldığı tarih 2026-09-29")
    assert icloud.approved_by == "seed"
    assert icloud.approved_at == NOW

    approved_services = set(
        db.scalars(
            select(Service.slug)
            .join(Plan)
            .join(PricePoint)
            .where(PricePoint.status == PriceStatus.APPROVED)
        )
    )
    assert approved_services == {"icloud-plus", "microsoft-365"}


def test_unverified_prices_are_pending_without_source(db: Session, seed_data: SeedFile):
    run_seed(db, seed_data, now=NOW)

    [netflix] = price_points_of(db, "netflix", "Temel")
    assert netflix.status is PriceStatus.PENDING
    assert netflix.source_type is SourceType.MANUAL
    assert netflix.source_url is None
    assert netflix.effective_from is None
    assert netflix.approved_by is None and netflix.approved_at is None
    assert netflix.note.startswith("seed.json referans: ShiftDelete")


def test_service_and_plan_fields(db: Session, seed_data: SeedFile):
    run_seed(db, seed_data, now=NOW)

    hb = db.scalars(select(Service).where(Service.slug == "hepsiburada-premium")).one()
    assert hb.initials == "HP"
    assert hb.category.slug == "e-ticaret"
    assert hb.notes.startswith("Önceki fiyat")

    prime = db.scalars(select(Service).where(Service.slug == "amazon-prime")).one()
    assert prime.category.slug == "e-ticaret"
    assert [c.slug for c in prime.extra_categories] == ["dizi-film"]

    chatgpt_web_go = db.scalars(
        select(Plan).join(Service).where(
            Service.slug == "chatgpt", Plan.name == "Go", Plan.channel == Channel.WEB
        )
    ).one()
    assert chatgpt_web_go.currency == "USD"
    assert chatgpt_web_go.notes.startswith("Web fiyatı dolar")

    order = list(db.scalars(select(Category.slug).order_by(Category.sort_order)))
    assert order[0] == "yapay-zeka" and order[-1] == "guvenlik"


def test_existing_records_are_not_overwritten(db: Session, seed_data: SeedFile):
    run_seed(db, seed_data, now=NOW)
    netflix = db.scalars(select(Service).where(Service.slug == "netflix")).one()
    netflix.name = "Netflix (admin düzeltmesi)"
    db.commit()

    run_seed(db, seed_data, now=NOW)
    db.expire_all()
    assert db.get(Service, netflix.id).name == "Netflix (admin düzeltmesi)"


def test_rejected_price_is_not_added_again(db: Session, seed_data: SeedFile):
    run_seed(db, seed_data, now=NOW)
    [point] = price_points_of(db, "spotify", "Bireysel")
    point.status = PriceStatus.REJECTED
    db.commit()

    run_seed(db, seed_data, now=NOW)
    points = price_points_of(db, "spotify", "Bireysel")
    assert len(points) == 1
    assert points[0].status is PriceStatus.REJECTED


def _first_plan(raw: dict) -> dict:
    return raw["kategoriler"][0]["servisler"][0]["paketler"][0]


@pytest.mark.parametrize(
    "breaks",
    [
        lambda r: _first_plan(r).update(fiyat=0),
        lambda r: _first_plan(r).update(fiyat=-5),
        lambda r: _first_plan(r).update(fiyat=1.999),
        lambda r: _first_plan(r).update(period="weekly"),
        lambda r: _first_plan(r).update(currency="EUR"),
        lambda r: _first_plan(r).update(fiyta=10),  # yazım hatalı alan
        lambda r: _first_plan(r).update(dogrulandi=True, referans_tarih=None),
        lambda r: _first_plan(r).update(dogrulandi=True, referans_tarih="12/2026"),
        lambda r: r["kategoriler"][1].update(slug=r["kategoriler"][0]["slug"]),
        lambda r: r["kategoriler"][0]["servisler"][0].update(ek_kategoriler=["yok-boyle"]),
        lambda r: r["kategoriler"][0]["servisler"][0]["paketler"].append(_first_plan(r)),
        lambda r: r["kategoriler"][0]["servisler"][0].update(slug="zamlar"),
        lambda r: r["kategoriler"][0]["servisler"][0].update(slug="yonetim"),
    ],
    ids=[
        "sifir-fiyat", "negatif-fiyat", "uc-ondalik", "gecersiz-donem", "gecersiz-para",
        "bilinmeyen-alan", "tarihsiz-onayli", "hatali-tarih", "tekrar-slug",
        "bilinmeyen-ek-kategori", "tekrar-paket", "ayrilmis-zamlar", "ayrilmis-yonetim",
    ],
)
def test_invalid_seed_is_rejected(raw_seed: dict, breaks):
    raw = copy.deepcopy(raw_seed)
    breaks(raw)
    with pytest.raises(ValidationError):
        # load_seed ile aynı yol: fiyatlar Decimal olarak okunur
        SeedFile.model_validate(json.loads(json.dumps(raw), parse_float=Decimal))


def test_invalid_file_writes_nothing(tmp_path, raw_seed: dict, capsys, monkeypatch):
    raw = copy.deepcopy(raw_seed)
    _first_plan(raw)["fiyat"] = -1
    bad = tmp_path / "seed.json"
    bad.write_text(json.dumps(raw), encoding="utf-8")

    def fail_if_called():
        raise AssertionError("Geçersiz dosyada veritabanına bağlanılmamalı")

    monkeypatch.setattr("scripts.seed.SessionLocal", fail_if_called)
    assert main(["--dosya", str(bad)]) == 1
    assert "hiçbir şey yazılmadı" in capsys.readouterr().err


def test_cli_output_names_the_database(connection, capsys, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    from app.config import get_settings

    # Komut test veritabanına (testin kendi işlemine) yazsın
    monkeypatch.setattr(
        "scripts.seed.SessionLocal",
        sessionmaker(bind=connection, join_transaction_mode="create_savepoint"),
    )
    assert main([]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == f"Veritabanı: {get_settings().test_db_name}"
    assert "Kategori" in out
