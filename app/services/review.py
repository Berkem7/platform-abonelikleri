"""Onay akışı: bekleyen fiyatları onaylama, reddetme, düzeltme ve elle fiyat girişi.

Fiyat tutarları asla değiştirilmez. Düzeltmede eski kayıt reddedilir ve doğru tutar yeni
bir satır olarak eklenir. Onaylarken sadece eksik olan kaynak linki ve geçerlilik tarihi
doldurulabilir; var olan kaynak değiştirilemez (farklıysa "Düzelt" kullanılır).
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import CheckRun, Plan, PricePoint, Service
from app.models.enums import CheckResult, PriceStatus
from app.schemas.admin import ApproveForm, EffectiveDateForm, PriceForm
from app.services.alerts import queue_price_change
from app.services.announcements import confirm_by_price
from app.services.pricing import effective_date, percent_change
from app.templating import format_money, format_pct
from app.timeutil import to_istanbul


class ReviewError(Exception):
    """Kullanıcıya gösterilecek Türkçe hata."""


class UnusualChange(ReviewError):
    """Elle yazılan tutar yayındakinden çok farklı: yazım hatası olabilir, ayrıca onay istenir."""


MAX_USUAL_RISE = Decimal(60)  # okuyuculardaki "şüpheli" sınırıyla aynı (%)


@dataclass(frozen=True)
class PendingItem:
    point: PricePoint
    current: PricePoint | None  # yayındaki (onaylı, yürürlükte) fiyat

    @property
    def plan(self) -> Plan:
        return self.point.plan

    @property
    def service(self) -> Service:
        return self.point.plan.service

    @property
    def diff_pct(self) -> Decimal | None:
        if self.current is None or self.current.currency != self.point.currency:
            return None
        return percent_change(self.current.amount, self.point.amount)


def current_approved(db: Session, plan_id: int, today: date) -> PricePoint | None:
    points = [
        p
        for p in db.scalars(
            select(PricePoint).where(PricePoint.plan_id == plan_id, PricePoint.status == PriceStatus.APPROVED)
        )
        if effective_date(p) <= today
    ]
    return max(points, key=lambda p: (effective_date(p), p.observed_at, p.id), default=None)


def pending_items(db: Session, today: date) -> list[PendingItem]:
    points = db.scalars(
        select(PricePoint)
        .where(PricePoint.status == PriceStatus.PENDING)
        .options(selectinload(PricePoint.plan).selectinload(Plan.service))
        .order_by(PricePoint.observed_at.desc(), PricePoint.id.desc())
    ).all()
    return [PendingItem(p, current_approved(db, p.plan_id, today)) for p in points]


def get_pending(db: Session, point_id: int) -> PricePoint:
    point = db.get(PricePoint, point_id)
    if point is None:
        raise ReviewError("Kayıt bulunamadı.")
    if point.status != PriceStatus.PENDING:
        raise ReviewError("Bu kayıt artık onay beklemiyor (daha önce onaylanmış veya reddedilmiş).")
    return point


def _append_note(point: PricePoint, line: str) -> None:
    point.note = f"{point.note}\n{line}" if point.note else line


def _mark_uncertain_day(db: Session, point: PricePoint) -> None:
    """Tarih, fiyatın ilk görüldüğü günse ve önceki kontrol dünden eskiyse (Mac kapalıydı) o gün kesin değildir."""
    seen = to_istanbul(point.observed_at).date()
    if point.effective_from != seen:
        return
    last_check = db.scalar(select(func.max(CheckRun.finished_at)).where(
        CheckRun.service_id == point.plan.service_id, CheckRun.finished_at < point.observed_at,
        CheckRun.result.is_not(None), CheckRun.result != CheckResult.FAILED))
    if last_check and (old_seen := to_istanbul(last_check).date()) < seen - timedelta(days=1):
        point.date_is_latest, point.old_price_seen_on = True, old_seen


def approve(db: Session, point: PricePoint, admin_email: str, form: ApproveForm, now: datetime) -> PricePoint:
    if point.status != PriceStatus.PENDING:
        raise ReviewError("Bu kayıt onay beklemiyor.")
    if point.source_url is None:
        if not form.source_url:
            raise ReviewError("Bu kaydın kaynağı yok: onaylamak için resmi kaynak linkini girin.")
        point.source_url = form.source_url
        point.source_type = form.source_type
    if point.effective_from is None:
        if form.effective_date_unknown:
            # Tarih uydurulmaz: fiyat yayınlanır, tarihe bağlı bilgiler gösterilmez
            point.effective_date_unknown = True
            _append_note(point, f"Geçerlilik tarihi bilinmiyor olarak onaylandı: {admin_email}, {now:%Y-%m-%d %H:%M} UTC")
        elif form.effective_from is None:
            raise ReviewError("Geçerlilik tarihini girin veya \"Geçerlilik tarihi bilinmiyor\" kutusunu işaretleyin.")
        else:
            point.effective_from = form.effective_from
            _mark_uncertain_day(db, point)
    point.status = PriceStatus.APPROVED
    point.approved_by = admin_email
    point.approved_at = now
    db.flush()
    queue_price_change(db, point, now)
    confirm_by_price(db, point)
    return point


def undated_prices(db: Session) -> list[PricePoint]:
    """Geçerlilik tarihi bilinmeyen onaylı fiyatlar (gerçek tarih bulunup girilmeyi bekler)."""
    return list(db.scalars(
        select(PricePoint)
        .where(PricePoint.status == PriceStatus.APPROVED, PricePoint.effective_date_unknown.is_(True))
        .options(selectinload(PricePoint.plan).selectinload(Plan.service))
        .order_by(PricePoint.observed_at.desc(), PricePoint.id.desc())
    ))


def set_effective_date(
    db: Session, point: PricePoint, admin_email: str, form: EffectiveDateForm, now: datetime
) -> PricePoint:
    """Tarihi bilinmeyen onaylı fiyata gerçek geçerlilik tarihini yazar. Tutar değişmez."""
    if point.status != PriceStatus.APPROVED or not point.effective_date_unknown:
        raise ReviewError("Bu kaydın geçerlilik tarihi zaten belli; sadece tarihi bilinmeyen onaylı fiyatlara tarih girilir.")
    seen = to_istanbul(point.observed_at).date()
    if form.effective_from > seen:
        raise ReviewError(f"Geçerlilik tarihi, fiyatın görüldüğü günden ({seen:%d.%m.%Y}) sonra olamaz.")
    point.effective_from = form.effective_from
    point.effective_date_unknown = False
    line = f"Geçerlilik tarihi girildi: {form.effective_from:%d.%m.%Y}, {admin_email}, {now:%Y-%m-%d %H:%M} UTC"
    _append_note(point, f"{line} — {form.note}" if form.note else line)
    db.flush()
    return point


def reject(db: Session, point: PricePoint, admin_email: str, reason: str | None, now: datetime) -> PricePoint:
    if point.status != PriceStatus.PENDING:
        raise ReviewError("Bu kayıt onay beklemiyor.")
    point.status = PriceStatus.REJECTED
    line = f"Reddedildi: {admin_email}, {now:%Y-%m-%d %H:%M} UTC"
    _append_note(point, f"{line} — {reason}" if reason else line)
    db.flush()
    return point


def _guard_unusual(db: Session, plan: Plan, form: PriceForm, today: date) -> None:
    current = current_approved(db, plan.id, today)
    if form.confirm_unusual or current is None or current.currency != plan.currency:
        return
    if form.effective_from < effective_date(current):
        return  # geçmişe ekleniyor, yayındaki fiyatı değiştirmez
    change = percent_change(current.amount, form.amount)
    if change > MAX_USUAL_RISE or change < 0:
        raise UnusualChange(
            f"Yayındaki fiyat {format_money(current.amount, current.currency)}, yazdığınız "
            f"{format_money(form.amount, plan.currency)} ({format_pct(change)}). Doğruysa aşağıdaki kutuyu işaretleyip yeniden gönderin."
        )


def _new_approved(plan: Plan, admin_email: str, form: PriceForm, now: datetime, note: str | None) -> PricePoint:
    return PricePoint(
        plan=plan,
        amount=form.amount,
        currency=plan.currency,
        effective_from=form.effective_from,
        observed_at=now,
        status=PriceStatus.APPROVED,
        source_type=form.source_type,
        source_url=form.source_url,
        approved_by=admin_email,
        approved_at=now,
        note=note,
    )


def correct(db: Session, point: PricePoint, admin_email: str, form: PriceForm, now: datetime) -> PricePoint:
    """Eski kayıt reddedilir, doğru tutar yeni onaylı satır olarak eklenir."""
    if point.status != PriceStatus.PENDING:
        raise ReviewError("Bu kayıt onay beklemiyor.")
    _guard_unusual(db, point.plan, form, to_istanbul(now).date())
    note = f"Düzeltme: #{point.id} numaralı kaydın yerine."
    if form.note:
        note += f" {form.note}"
    new = _new_approved(point.plan, admin_email, form, now, note)
    db.add(new)
    db.flush()
    point.status = PriceStatus.REJECTED
    _append_note(point, f"Düzeltildi → #{new.id}: {admin_email}, {now:%Y-%m-%d %H:%M} UTC")
    db.flush()
    queue_price_change(db, new, now)
    confirm_by_price(db, new)
    return new


def add_manual_price(db: Session, plan: Plan, admin_email: str, form: PriceForm, now: datetime) -> PricePoint:
    duplicate = db.scalars(
        select(PricePoint.id).where(
            PricePoint.plan_id == plan.id,
            PricePoint.status == PriceStatus.APPROVED,
            PricePoint.amount == form.amount,
            PricePoint.effective_from == form.effective_from,
        )
    ).first()
    if duplicate is not None:
        raise ReviewError("Bu paket için aynı tarih ve tutarda onaylı bir kayıt zaten var.")
    _guard_unusual(db, plan, form, to_istanbul(now).date())
    point = _new_approved(plan, admin_email, form, now, form.note)
    db.add(point)
    db.flush()
    queue_price_change(db, point, now)
    confirm_by_price(db, point)
    return point
