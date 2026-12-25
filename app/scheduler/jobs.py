"""Zamanlanmış görevler: resmi sayfa kontrolleri ve TCMB kuru.

Her servis kendi kilidi ve kendi veritabanı işlemiyle kontrol edilir: biri bozulursa
diğerleri kaydedilmiş kalır, aynı servis için iki kontrol aynı anda çalışmaz.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.email.sender import try_send_email
from app.fetchers import FETCHERS
from app.fetchers.base import PageClient
from app.models import CheckRun, FxRate, Service
from app.models.base import utcnow
from app.models.enums import CheckMode, CheckTrigger
from app.services.alerts import has_due_alerts, purge_expired, send_due_alerts
from app.services.backup import BackupError, create_backup
from app.services.checks import CheckSkipped, check_service
from app.services.fx import FxOutcome, update_fx_rate
from app.services.locks import ServiceBusy, service_lock
from app.services.manual_reminder import reminder_due, send_reminder
from app.services.news import scan_news
from app.services.reports import purge_handled
from app.timeutil import today_istanbul

logger = logging.getLogger("app.scheduler")

FX_PATIENCE = timedelta(days=10)  # kur bu kadar gündür alınamıyorsa haber verilir (bayram tatilleri 9 gün sürebiliyor)


@dataclass(frozen=True)
class ServiceCheck:
    slug: str
    run: CheckRun | None = None  # None: atlandı
    skipped: str | None = None


def checkable_service_ids(db: Session, not_checked_since: datetime | None = None) -> list[tuple[int, str]]:
    """Okuyucusu olan, aktif ve otomatik kontrol modundaki servisler.

    not_checked_since verilirse o andan sonra zaten kontrol edilmiş olanlar listeye girmez.
    """
    query = select(Service.id, Service.slug).where(
        Service.is_active.is_(True), Service.check_mode == CheckMode.AUTO, Service.slug.in_(FETCHERS)
    )
    if not_checked_since is not None:
        query = query.where(Service.id.not_in(select(CheckRun.service_id).where(CheckRun.started_at >= not_checked_since)))
    rows = db.execute(query.order_by(Service.slug)).all()
    return [(row.id, row.slug) for row in rows]


def check_one(
    session_factory: sessionmaker,
    engine: Engine,
    service_id: int,
    slug: str,
    trigger: CheckTrigger,
    client: PageClient,
    html: str | None = None,
) -> ServiceCheck:
    """Tek servisi kilit altında kontrol eder ve kaydeder. Kilit doluysa veya kontrol edilemezse atlar.

    Planlı kontrolde servis başına e-posta gitmez; hepsi bitince tek özet gider (app/scheduler/report.py).
    """
    try:
        with service_lock(engine, service_id), session_factory() as db:
            service = db.get(Service, service_id)
            try:
                outcome = check_service(db, service, trigger, client, html=html, notify=trigger != CheckTrigger.SCHEDULE)
            except CheckSkipped as exc:
                db.rollback()
                return ServiceCheck(slug, skipped=str(exc))
            db.commit()
            db.refresh(outcome.run)  # oturum kapandıktan sonra da sonuç okunabilsin
            return ServiceCheck(slug, run=outcome.run)
    except ServiceBusy as exc:
        return ServiceCheck(slug, skipped=str(exc))


def run_scheduled_checks(
    session_factory: sessionmaker,
    engine: Engine,
    client_factory: Callable[[], PageClient] = PageClient,
    trigger: CheckTrigger = CheckTrigger.SCHEDULE,
    not_checked_since: datetime | None = None,
) -> list[ServiceCheck]:
    with session_factory() as db:
        targets = checkable_service_ids(db, not_checked_since)
    logger.info("Zamanlanmış kontrol başladı: %d servis", len(targets))
    results = check_services(session_factory, engine, targets, trigger, client_factory)
    logger.info("Zamanlanmış kontrol bitti")
    return results


def check_services(
    session_factory: sessionmaker,
    engine: Engine,
    targets: list[tuple[int, str]],
    trigger: CheckTrigger = CheckTrigger.SCHEDULE,
    client_factory: Callable[[], PageClient] = PageClient,
) -> list[ServiceCheck]:
    """Verilen servisleri (id, slug) sırayla kontrol eder."""
    results = []
    with client_factory() as client:
        for service_id, slug in targets:
            try:
                result = check_one(session_factory, engine, service_id, slug, trigger, client)
            except Exception:  # bir servisin beklenmeyen hatası diğerlerini durdurmasın
                logger.exception("%s kontrolünde beklenmeyen hata", slug)
                continue
            results.append(result)
            if result.run is not None:
                logger.info("%s: %s", slug, result.run.result.value)
            else:
                logger.info("%s: atlandı — %s", slug, result.skipped)
    return results


def run_news_scan(
    session_factory: sessionmaker, engine: Engine, client_factory: Callable[[], PageClient] = PageClient
) -> int:
    """Zam haberi olan servisin resmi sayfasını hemen kontrol eder. Habere dayanarak e-posta gitmez.

    Okunabilen besleme sayısını döndürür.
    """
    with client_factory() as client, session_factory() as db:
        scan = scan_news(db, client, utcnow())
        extra_checks = []
        for alert in scan.matched:
            service = alert.service
            logger.info("Zam haberi: %s", service.slug)
            if service.slug in FETCHERS and service.check_mode == CheckMode.AUTO:
                extra_checks.append((service.id, service.slug))
        db.commit()
        for service_id, slug in extra_checks:
            try:
                check_one(session_factory, engine, service_id, slug, CheckTrigger.EARLY_WARNING, client)
            except Exception:
                logger.exception("%s erken uyarı kontrolünde beklenmeyen hata", slug)
    return scan.feeds_ok


def run_mail_jobs(session_factory: sessionmaker, now: datetime, network: Callable[[], bool]) -> bool:
    """Alarm bildirimleri, süresi dolan kayıtların silinmesi ve haftalık hatırlatma. Gönderilemeyen varsa False."""
    with session_factory() as db:
        purge_expired(db, now)
        purge_handled(db, now)
        db.commit()
        alerts_due, reminder = has_due_alerts(db, now), reminder_due(db, now)
    if not (alerts_due or reminder):
        return True
    if not network():
        return True  # hata değil: internet gelince bir dakika içinde gönderilir
    ok = send_due_alerts(session_factory, now) if alerts_due else True
    if reminder:
        with session_factory() as db:
            ok = send_reminder(db, now) and ok
            db.commit()
    return ok


def run_backup(settings: Settings, today: date) -> bool:
    """Günün veritabanı yedeği. Alınamazsa False; e-postayı çağıran bir kez gönderir."""
    try:
        path = create_backup(settings, today)
    except BackupError as exc:
        logger.error("Veritabanı yedeği alınamadı: %s", exc)
        return False
    logger.info("Veritabanı yedeği alındı: %s", path.name)
    return True


def notify_backup_failed(settings: Settings) -> None:
    if settings.admin_notify_email:
        try_send_email(settings.admin_notify_email, "[Yedek] Veritabanı yedeği alınamadı",
                       "Bugünün veritabanı yedeği alınamadı. Eski yedekler duruyor, fiyatlar etkilenmedi.\n"
                       "Yarım saatte bir yeniden denenecek. Elle denemek için:\n.venv/bin/python -m scripts.backup al")


def run_fx_update(
    session_factory: sessionmaker, client_factory: Callable[[], PageClient] = PageClient
) -> tuple[FxOutcome, str]:
    with client_factory() as client, session_factory() as db:
        outcome, message = update_fx_rate(db, client)
        db.commit()
        latest = db.scalar(select(func.max(FxRate.date)))
    logger.info("TCMB kuru: %s", message)
    if outcome == FxOutcome.FAILED and (latest is None or today_istanbul() - latest > FX_PATIENCE):
        to = get_settings().admin_notify_email
        if to:
            try_send_email(to, "[Döviz kuru] TCMB kuru alınamadı", f"{message}\n\nKur tahmin edilmedi, kayıt açılmadı.")
    return outcome, message
