""""Bize ulaşın", "Fiyat yanlış mı? Bildir" ve "Aboneliğiniz listede yok mu?" formları: kayıt, admin'e haber, ekstra resmi sayfa kontrolü ve eski kayıtların silinmesi.

Bildirimdeki fiyat hiçbir zaman kendiliğinden kullanılmaz; sadece "resmi sayfaya bak" uyarısıdır.
"""

import logging
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.config import get_settings
from app.email.sender import try_send_email
from app.fetchers.base import PageClient
from app.models import CheckRun, Service, UserReport
from app.models.base import utcnow
from app.models.enums import CheckTrigger, ContactTopic
from app.services.images import clean_image

logger = logging.getLogger("app.reports")

UPLOAD_DIR = get_settings().data_path / "uploads"  # herkese açık klasör değil; sadece admin görür
MIN_MESSAGE, MAX_MESSAGE = 10, 1000
MIN_NAME, MAX_NAME = 2, 80
MAX_OPEN = 300  # form doldurularak disk şişirilemesin
MAX_MAILS_PER_DAY = 20
CHECK_WAIT = timedelta(hours=1)  # son kontrolden bu kadar geçmediyse site yeniden istenmez
KEEP_HANDLED = timedelta(days=90)


class ReportsFull(Exception):
    pass


def open_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(UserReport).where(UserReport.handled_at.is_(None))) or 0


def save_report(db: Session, service: Service, message: str, screenshot: bytes | None, now: datetime) -> UserReport:
    """Kaydeder. Görüntü kabul edilmezse ImageRejected; hiçbir şey kaydedilmez."""
    if open_count(db) >= MAX_OPEN:
        raise ReportsFull
    name = None
    if screenshot:
        data, suffix = clean_image(screenshot)
        name = secrets.token_hex(16) + suffix
        UPLOAD_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = UPLOAD_DIR / name
        path.write_bytes(data)
        path.chmod(0o600)
    report = UserReport(service=service, message=message, screenshot_path=name, created_at=now)
    db.add(report)
    db.flush()
    return report


def save_missing(db: Session, name: str, message: str, now: datetime) -> UserReport:
    """Ziyaretçinin listede bulamadığı abonelik."""
    if open_count(db) >= MAX_OPEN:
        raise ReportsFull
    report = UserReport(missing_name=name, message=message, created_at=now)
    db.add(report)
    db.flush()
    return report


def save_contact(db: Session, topic: ContactTopic, service: Service | None, message: str, now: datetime) -> UserReport:
    """"Bize ulaşın" formu."""
    if open_count(db) >= MAX_OPEN:
        raise ReportsFull
    report = UserReport(topic=topic, service=service, message=message, created_at=now)
    db.add(report)
    db.flush()
    return report


def screenshot_file(report: UserReport) -> Path | None:
    if not report.screenshot_path:
        return None
    base = UPLOAD_DIR.resolve()
    path = (base / report.screenshot_path).resolve()
    return path if path.is_relative_to(base) and path.is_file() else None


def mark_handled(report: UserReport, now: datetime) -> None:
    """İş bitince ekran görüntüsü hemen silinir (içinde kişisel bilgi olabilir)."""
    if path := screenshot_file(report):
        path.unlink()
    report.screenshot_path = None
    report.handled_at = report.handled_at or now


def purge_handled(db: Session, now: datetime) -> None:
    for report in db.scalars(select(UserReport).where(UserReport.handled_at <= now - KEEP_HANDLED)):
        db.delete(report)


def list_reports(db: Session) -> tuple[list[UserReport], list[UserReport]]:
    query = select(UserReport).options(selectinload(UserReport.service)).order_by(UserReport.id.desc())
    return (list(db.scalars(query.where(UserReport.handled_at.is_(None)))),
            list(db.scalars(query.where(UserReport.handled_at.is_not(None)).limit(20))))


def follow_up(session_factory: sessionmaker, engine: Engine, report_id: int, client_factory=PageClient) -> None:
    """Formdan sonra arka planda: admin'e e-posta ve servisin resmi sayfasına ekstra kontrol.

    Resmi sayfaya sadece fiyatla ilgili bildirimde bakılır; diğerlerinde sadece e-posta gider.
    """
    from app.scheduler.jobs import check_one  # jobs bu modülü kullanır (purge); döngü olmasın

    now = utcnow()
    with session_factory() as db:
        report = db.get(UserReport, report_id)
        if report is None:
            return
        service = report.service
        today = db.scalar(select(func.count()).select_from(UserReport).where(UserReport.created_at > now - timedelta(days=1)))
        settings = get_settings()
        if report.topic and not (report.topic.is_price and service):
            if settings.admin_notify_email and today <= MAX_MAILS_PER_DAY:
                try_send_email(
                    settings.admin_notify_email, f"[Bize ulaşın] {report.title}",
                    f"Bir ziyaretçi \"Bize ulaşın\" formundan yazdı.\n\nKonu: {report.topic.label}\n"
                    + (f"Servis: {service.name}\n" if service else "")
                    + f"\nYazdığı:\n{report.message}\n\n"
                    f"Bildirimi aç:\n{settings.site_url.rstrip('/')}/yonetim/bildirimler\n",
                )
            return
        if service is None:
            if settings.admin_notify_email and today <= MAX_MAILS_PER_DAY:
                try_send_email(
                    settings.admin_notify_email, f"[Eksik abonelik] {report.missing_name}",
                    f"Bir ziyaretçi listede bulamadığı bir aboneliği bildirdi.\n\nAbonelik: {report.missing_name}\n"
                    f"Notu: {report.message or '(yazmadı)'}\n\n"
                    f"Bildirimi aç:\n{settings.site_url.rstrip('/')}/yonetim/bildirimler\n",
                )
            return
        if settings.admin_notify_email and today <= MAX_MAILS_PER_DAY:
            try_send_email(
                settings.admin_notify_email, f"[Bildirim] {service.name} fiyatı yanlış olabilir",
                f"Bir ziyaretçi {service.name} için bildirim gönderdi. Doğru olmayabilir; sitede hiçbir şey değişmedi.\n\n"
                + (f"Konu: {report.topic.label}\n\n" if report.topic else "") +
                f"Yazdığı:\n{report.message}\n\n"
                + ("Ekran görüntüsü de ekledi.\n\n" if report.screenshot_path else "")
                + f"1) Resmi sayfaya bak:\n{service.official_url or '(resmi adres kayıtlı değil)'}\n\n"
                f"2) Bildirimi aç:\n{settings.site_url.rstrip('/')}/yonetim/bildirimler\n",
            )
        recent = db.scalar(select(CheckRun.id).where(
            CheckRun.service_id == service.id, CheckRun.started_at > now - CHECK_WAIT).limit(1))
        service_id, slug = service.id, service.slug
    if recent is not None:
        return
    try:
        with client_factory() as client:
            result = check_one(session_factory, engine, service_id, slug, CheckTrigger.USER_REPORT, client)
        logger.info("%s bildirimi üzerine kontrol: %s", slug, result.skipped or result.run.result.value)
    except Exception:  # bildirim kaydedildi; kontrol hatası ziyaretçiyi etkilemez
        logger.exception("%s bildirimi üzerine yapılan kontrolde beklenmeyen hata", slug)
