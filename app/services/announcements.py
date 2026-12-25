"""Duyurulan zam: resmi olarak duyurulmuş, tarihi gelmemiş yeni fiyat. Yayındaki fiyatı değiştirmez.

Tarihi gelince resmi sayfa kontrolü yeni fiyatı bulur, admin onaylar; duyuru o zaman "doğrulandı" olur.
"""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Announcement, Plan, PricePoint
from app.models.enums import AnnouncementStatus
from app.schemas.admin import AnnouncementForm


class AnnouncementError(Exception):
    """Kullanıcıya gösterilecek Türkçe hata."""


def _open(db: Session, *where) -> list[Announcement]:
    return list(db.scalars(
        select(Announcement).where(Announcement.status == AnnouncementStatus.ANNOUNCED, *where)
        .options(selectinload(Announcement.plan).selectinload(Plan.service))
        .order_by(Announcement.effective_date, Announcement.id)
    ))


def open_announcements(db: Session) -> list[Announcement]:
    return _open(db)


def overdue_announcements(db: Session, today: date) -> list[Announcement]:
    """Tarihi geldiği halde resmi sayfadan doğrulanmamış duyurular."""
    return _open(db, Announcement.effective_date <= today)


def announce(db: Session, plan: Plan, form: AnnouncementForm, today: date) -> Announcement:
    if form.effective_date <= today:
        raise AnnouncementError("Yürürlük tarihi bugünden sonra olmalı. Zam başladıysa \"Elle fiyat gir\" sayfasını kullanın.")
    if _open(db, Announcement.plan_id == plan.id):
        raise AnnouncementError("Bu paket için açık bir duyuru zaten var. Önce onu iptal edin.")
    item = Announcement(plan=plan, new_amount=form.new_amount, effective_date=form.effective_date, source_url=form.source_url)
    db.add(item)
    db.flush()
    return item


def cancel(db: Session, item: Announcement) -> None:
    if item.status != AnnouncementStatus.ANNOUNCED:
        raise AnnouncementError("Bu duyuru artık açık değil.")
    item.status = AnnouncementStatus.CANCELLED


def confirm_by_price(db: Session, point: PricePoint) -> None:
    """Onaylanan fiyat duyurulan tutarla aynıysa duyuru kapanır."""
    for item in _open(db, Announcement.plan_id == point.plan_id, Announcement.new_amount == point.amount):
        item.status = AnnouncementStatus.CONFIRMED
