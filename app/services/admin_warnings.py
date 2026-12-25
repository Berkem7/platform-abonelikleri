"""Yönetim ana ekranındaki uyarılar: e-posta gelmese bile bir şeylerin durduğu görülsün."""

from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import CheckRun
from app.services.alerts import stuck_alerts
from app.services.announcements import overdue_announcements
from app.services.backup import list_backups
from app.templating import format_check_time, format_date
from app.timeutil import to_istanbul

CHECKS_LATE = timedelta(hours=26)
BACKUP_LATE = timedelta(days=2)


def _backup_warning(today: date) -> str | None:
    settings = get_settings()
    if not settings.backup_enabled:
        return None
    backups = list_backups(settings)
    if backups and today - backups[0][0] <= BACKUP_LATE:
        return None
    last = f"en son {format_date(backups[0][0])} tarihinde alındı" if backups else "henüz hiç alınmadı"
    return f"Veritabanı yedeği {last}. Elle almak için Terminal'de .venv/bin/python -m scripts.backup al yazın."


def admin_warnings(db: Session, now: datetime) -> list[str]:
    warnings = []
    last = db.scalar(select(func.max(CheckRun.started_at)))
    if last is not None and now - last > CHECKS_LATE:
        warnings.append(f"Fiyatlar en son {format_check_time(last, now)} kontrol edildi. Mac açıkken birkaç dakika içinde "
                        "kendiliğinden kontrol edilmezse Terminal'de bin/site durum yazın.")
    if count := stuck_alerts(db, now):
        warnings.append(f"{count} fiyat alarmı e-postası bir gündür gönderilemedi. Gmail uygulama şifresi iptal edilmiş olabilir.")
    for item in overdue_announcements(db, to_istanbul(now).date()):
        warnings.append(f"{item.plan.service.name} {item.plan.name} için duyurulan zammın tarihi geldi "
                        f"({format_date(item.effective_date)}) ama yeni fiyat henüz onaylanmadı. Resmi sayfadan bakın.")
    if warning := _backup_warning(to_istanbul(now).date()):
        warnings.append(warning)
    return warnings
