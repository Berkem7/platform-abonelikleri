"""Haftalık hatırlatma: programın resmi sayfadan okuyamadığı fiyatlar admin'e listelenir.

Bu fiyatlar kendiliğinden güncellenmez; sitede eski fiyat kalmasın diye haftada bir elle bakılır.
"""

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.email.sender import try_send_email
from app.fetchers import get_fetcher
from app.models import JobMark, Plan, Service
from app.models.enums import Channel, CheckMode
from app.services.review import current_approved
from app.templating import CHANNEL_LABEL, PERIOD_LABEL, format_money
from app.text import turkish_sort_key
from app.timeutil import to_istanbul

MARK = "manual-price-reminder"
INTERVAL = timedelta(days=7)
EARLIEST_HOUR = 9


def manual_plans(db: Session) -> list[tuple[Service, list[Plan]]]:
    """Otomatik okunmayan aktif paketler, servis adına göre."""
    found = []
    services = db.scalars(select(Service).where(Service.is_active.is_(True)).options(selectinload(Service.plans))).all()
    for service in sorted(services, key=lambda s: turkish_sort_key(s.name)):
        fetcher = get_fetcher(service.slug)
        auto = service.check_mode == CheckMode.AUTO and fetcher is not None
        covered = {(s.name, s.period, s.channel) for s in (*fetcher.plans, *fetcher.offer_plans)} if auto else set()
        plans = [p for p in service.plans if p.is_active and (p.name, p.period, p.channel) not in covered]
        if plans:
            found.append((service, plans))
    return found


def reminder_due(db: Session, now: datetime) -> bool:
    if to_istanbul(now).hour < EARLIEST_HOUR:
        return False
    mark = db.get(JobMark, MARK)
    return mark is None or now - mark.done_at >= INTERVAL


def send_reminder(db: Session, now: datetime) -> bool:
    """Gönderilemezse işaret konmaz, sonra yeniden denenir. Commit etmez."""
    to = get_settings().admin_notify_email
    groups = manual_plans(db)
    if to and groups:
        blocks = []
        for service, plans in groups:
            lines = [service.name]
            for plan in plans:
                current = current_approved(db, plan.id, to_istanbul(now).date())
                channel = f" · {CHANNEL_LABEL[plan.channel]}" if plan.channel != Channel.WEB else ""
                price = format_money(current.amount, current.currency) if current else "fiyat yok"
                lines.append(f"  {plan.name} · {PERIOD_LABEL[plan.period]}{channel}: sitede {price}")
            links = dict.fromkeys(p.source_url or service.official_url or "servisin uygulaması" for p in plans)
            lines.append(f"  Bakılacak yer: {', '.join(links)}")
            blocks.append("\n".join(lines))
        body = (
            "Program bu fiyatları resmi sayfadan kendisi okuyamıyor. Haftada bir gözünüzle bakın.\n\n"
            + "\n\n".join(blocks)
            + "\n\nFiyat aynıysa bir şey yapmayın. Değiştiyse veya sitede yoksa buradan girin:\n"
            f"{get_settings().site_url.rstrip('/')}/yonetim/fiyat-gir\n"
        )
        if not try_send_email(to, "[Haftalık] Elle bakılacak fiyatlar", body):
            return False
    mark = db.get(JobMark, MARK)
    if mark is None:
        db.add(JobMark(name=MARK, done_at=now))
    else:
        mark.done_at = now
    return True
