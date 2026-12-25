"""Zam alarmı: kayıt, e-postayla doğrulama, bildirim kuyruğu, kapatma ve veri silme.

- Alarm, e-postadaki linkin sayfasında düğmeye basılınca açılır. 48 saatte onaylanmayan kayıt silinir.
- Link anahtarının sadece SHA-256 özeti saklanır; kullanılınca silinir, süresi dolunca geçmez.
- Forma cevap, adresin kayıtlı olup olmadığını belli etmez; bilgi sadece o adrese e-postayla gider.
- Fiyat onaylanınca açık alarmlar sıraya yazılır, işçi süreci gönderir (send_due_alerts). Aynı servisin
  arka arkaya onaylanan paketleri tek e-postada toplanır; bir değişiklik bir alarma bir kez gider.
"""

import hashlib
import logging
import re
import secrets
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.config import get_settings
from app.email.sender import EmailError, RecipientRefusedError, mask_email, send_email
from app.models import AlertDelivery, AlertSubscription, AlertToken, Plan, PricePoint, Service, TokenPurpose
from app.models.enums import Channel, PriceStatus
from app.services.pricing import change_label, effective_date, percent_change
from app.templating import CHANNEL_LABEL, PERIOD_LABEL, format_money, format_pct

logger = logging.getLogger("app.alerts")

CONFIRM_TTL = timedelta(hours=48)
LINK_TTL = timedelta(days=365)
RESEND_WAIT = timedelta(minutes=10)  # aynı alarm için doğrulama e-postası bundan sık gitmez
MAX_CONFIRM_MAILS_PER_DAY = 5  # bir adrese günde en fazla (başkasının adresini yazıp rahatsız etmeye karşı)
MAX_CONFIRM_MAILS_TOTAL = 80  # bütün adreslere bir günde (Resend ücretsiz sınırı 100): site, tanımadığı kişilere toplu e-posta atmak için kullanılamasın
MAX_SERVICES = 30
SETTLE = timedelta(minutes=10)  # arka arkaya onaylar tek e-postada toplansın
GIVE_UP = timedelta(days=30)  # Mac uzun süre kapalı kalsa da bildirim kaybolmasın
STUCK_AFTER = timedelta(days=1)  # bu kadar bekleyen bildirim yönetim ekranında uyarı olur
MAX_FAILURES = 3  # arka arkaya bu kadar gönderim olmazsa sorun e-posta servisindedir; sonra denenir

_EMAIL = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+")
_PATHS = {TokenPurpose.CONFIRM: "onay", TokenPurpose.UNSUBSCRIBE: "kapat", TokenPurpose.DELETE_ALL: "sil"}


class AlertLimitReached(Exception):
    """Bir adres en fazla MAX_SERVICES servis takip edebilir."""


class TooManyRequests(Exception):
    """Bugün gönderilebilecek doğrulama e-postası sayısı doldu."""


def normalize_email(value: str) -> str | None:
    """Küçük harfe çevirir; geçerli bir adres değilse None. Satır sonu gibi karakterler kabul edilmez."""
    email = value.strip().lower()
    local = email.partition("@")[0]
    if len(email) > 254 or not _EMAIL.fullmatch(email) or local.startswith(".") or local.endswith(".") or ".." in local:
        return None
    return email


# ---------- Link anahtarları ----------


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _link(db: Session, purpose: TokenPurpose, sub: AlertSubscription, now: datetime) -> str:
    raw = secrets.token_urlsafe(32)
    db.add(AlertToken(
        purpose=purpose, token_hash=_hash(raw), email=sub.email,
        subscription=None if purpose == TokenPurpose.DELETE_ALL else sub,
        created_at=now, expires_at=now + (CONFIRM_TTL if purpose == TokenPurpose.CONFIRM else LINK_TTL),
    ))
    return f"{get_settings().site_url.rstrip('/')}/alarm/{_PATHS[purpose]}/{raw}"


def find_token(db: Session, purpose: TokenPurpose, raw: str, now: datetime) -> AlertToken | None:
    return db.scalars(
        select(AlertToken).where(
            AlertToken.token_hash == _hash(raw), AlertToken.purpose == purpose, AlertToken.expires_at > now
        )
    ).one_or_none()


def _footer(db: Session, sub: AlertSubscription, now: datetime) -> str:
    return (
        f"Bu alarmı kapat:\n{_link(db, TokenPurpose.UNSUBSCRIBE, sub, now)}\n\n"
        f"Tüm alarmlarımı ve verilerimi sil:\n{_link(db, TokenPurpose.DELETE_ALL, sub, now)}\n"
    )


# ---------- Kayıt ----------


def _recent_tokens(db: Session, since: datetime, *where) -> int:
    return db.scalar(select(func.count()).select_from(AlertToken).where(AlertToken.created_at > since, *where)) or 0


def request_alert(db: Session, service: Service, email: str, now: datetime) -> None:
    """Doğrulama e-postası gönderir; alarm zaten açıksa kapatma linkini. Gönderilemezse EmailError."""
    sub = db.scalars(
        select(AlertSubscription).where(AlertSubscription.email == email, AlertSubscription.service_id == service.id)
    ).one_or_none()

    if sub is not None and sub.confirmed_at is not None:
        if _recent_tokens(db, now - timedelta(days=1), AlertToken.subscription_id == sub.id):
            return
        body = f"{service.name} için fiyat alarmınız zaten açık. Fiyatı değişince size yazacağız.\n\n{_footer(db, sub, now)}"
        send_email(email, f"{service.name} alarmınız zaten açık", body)
        db.flush()
        return

    confirm = AlertToken.purpose == TokenPurpose.CONFIRM
    if _recent_tokens(db, now - timedelta(days=1), confirm, AlertToken.email == email) >= MAX_CONFIRM_MAILS_PER_DAY:
        logger.warning("Günlük doğrulama e-postası sınırı doldu: %s", mask_email(email))
        return
    if _recent_tokens(db, now - timedelta(days=1), confirm) >= MAX_CONFIRM_MAILS_TOTAL:
        logger.error("Bütün site için günlük doğrulama e-postası sınırı doldu (%d).", MAX_CONFIRM_MAILS_TOTAL)
        raise TooManyRequests
    if sub is None:
        sub = AlertSubscription(email=email, service=service, created_at=now)
        db.add(sub)
        db.flush()
    elif _recent_tokens(db, now - RESEND_WAIT, confirm, AlertToken.subscription_id == sub.id):
        return
    sub.created_at = now  # 48 saatlik süre son istekten başlar
    body = (
        f"{service.name} fiyatı değişince size e-posta gönderelim mi?\n\n"
        f"Alarmı açmak için bu sayfadaki düğmeye basın (48 saat geçerli):\n{_link(db, TokenPurpose.CONFIRM, sub, now)}\n\n"
        "Bunu siz istemediyseniz bir şey yapmayın; kayıt 48 saat sonra kendiliğinden silinir. Hemen silmek için:\n"
        f"{_link(db, TokenPurpose.DELETE_ALL, sub, now)}\n"
    )
    send_email(email, f"{service.name} fiyat alarmını onaylayın", body)
    db.flush()


def confirm(db: Session, token: AlertToken, now: datetime) -> Service:
    sub = token.subscription
    active = db.scalar(
        select(func.count()).select_from(AlertSubscription)
        .where(AlertSubscription.email == sub.email, AlertSubscription.confirmed_at.is_not(None))
    )
    if active >= MAX_SERVICES:
        raise AlertLimitReached
    sub.confirmed_at = now
    db.execute(delete(AlertToken).where(
        AlertToken.subscription_id == sub.id, AlertToken.purpose == TokenPurpose.CONFIRM
    ))
    db.flush()
    return sub.service


def unsubscribe(db: Session, token: AlertToken) -> Service:
    """Alarmı siler; adresin başka kaydı kalmadıysa o adrese ait anahtarlar da silinir."""
    service, email = token.subscription.service, token.email
    db.execute(delete(AlertSubscription).where(AlertSubscription.id == token.subscription_id))
    if not db.scalar(select(func.count()).select_from(AlertSubscription).where(AlertSubscription.email == email)):
        db.execute(delete(AlertToken).where(AlertToken.email == email))
    db.expire_all()
    return service


def delete_all(db: Session, token: AlertToken) -> None:
    email = token.email
    db.execute(delete(AlertSubscription).where(AlertSubscription.email == email))  # sıradaki e-postalar da silinir
    db.execute(delete(AlertToken).where(AlertToken.email == email))
    db.expire_all()


def purge_expired(db: Session, now: datetime) -> None:
    """Onaylanmamış kayıtlar ve süresi dolan anahtarlar saklanmaz."""
    db.execute(delete(AlertSubscription).where(
        AlertSubscription.confirmed_at.is_(None), AlertSubscription.created_at <= now - CONFIRM_TTL
    ))
    db.execute(delete(AlertToken).where(AlertToken.expires_at <= now))
    orphaned = select(AlertSubscription.id).where(AlertSubscription.email == AlertToken.email).exists()
    db.execute(delete(AlertToken).where(~orphaned).execution_options(synchronize_session=False))


# ---------- Fiyat değişince ----------


def queue_price_change(db: Session, point: PricePoint, now: datetime) -> int:
    """Yeni onaylanan fiyat paketin en güncel fiyatıysa ve öncekinden farklıysa açık alarmları sıraya yazar.

    Geçmişe eklenen fiyat, ilk fiyat ve aynı tutar bildirilmez.
    """
    def order(p: PricePoint):
        return effective_date(p), p.observed_at, p.id

    others = db.scalars(select(PricePoint).where(
        PricePoint.plan_id == point.plan_id, PricePoint.status == PriceStatus.APPROVED, PricePoint.id != point.id
    )).all()
    previous = max(others, key=order, default=None)
    if previous is None or order(previous) > order(point):
        return 0
    if previous.currency != point.currency or previous.amount == point.amount:
        return 0
    service_id = db.scalar(select(Plan.service_id).where(Plan.id == point.plan_id))
    subs = db.scalars(select(AlertSubscription.id).where(
        AlertSubscription.service_id == service_id, AlertSubscription.confirmed_at.is_not(None)
    )).all()
    db.add_all(AlertDelivery(subscription_id=s, price_point_id=point.id, previous_point_id=previous.id, queued_at=now)
               for s in subs)
    db.flush()
    return len(subs)


def _change_lines(old: PricePoint, new: PricePoint) -> str:
    plan = new.plan
    label = f"{plan.name} · {PERIOD_LABEL[plan.period]}"
    if plan.channel != Channel.WEB:
        label += f" · {CHANNEL_LABEL[plan.channel]}"
    lines = [f"{label}: {format_money(old.amount, old.currency)} → {format_money(new.amount, new.currency)} "
             f"({format_pct(percent_change(old.amount, new.amount))})"]
    if when := change_label(new):
        lines.append(f"  Geçerlilik tarihi: {when}")
    if new.source_url:
        lines.append(f"  Resmi kaynak: {new.source_url}")
    return "\n".join(lines)


def _is_correction(db: Session, sub: AlertSubscription, old: PricePoint, new: PricePoint) -> bool:
    return effective_date(old) == effective_date(new) and db.scalar(select(AlertDelivery.id).where(
        AlertDelivery.subscription_id == sub.id, AlertDelivery.price_point_id == old.id, AlertDelivery.sent_at.is_not(None)
    )) is not None


def _change_email(db: Session, sub: AlertSubscription, changes: list[tuple[PricePoint, PricePoint]], now: datetime):
    service = sub.service
    risen = [new.amount > old.amount for old, new in changes]
    title = "zamlandı" if all(risen) else "fiyatı düştü" if not any(risen) else "fiyatları değişti"
    # Önceki e-postada giden tutar aynı geçerlilik tarihiyle değiştirildiyse bu yeni bir zam değil, düzeltmedir
    if all(_is_correction(db, sub, old, new) for old, new in changes):
        title = "için fiyat düzeltmesi"
    body = (
        f"{service.name} {title}:\n\n" + "\n\n".join(_change_lines(old, new) for old, new in changes)
        + f"\n\nServisin sayfası:\n{get_settings().site_url.rstrip('/')}/{service.slug}\n\n"
        "Ödeme yapmadan önce güncel fiyatı resmi sitede kontrol edin.\n\n---\n" + _footer(db, sub, now)
    )
    return f"{service.name} {title}", body


def _waiting(now: datetime):
    return AlertDelivery.sent_at.is_(None), AlertDelivery.queued_at > now - GIVE_UP


def has_due_alerts(db: Session, now: datetime) -> bool:
    return db.scalar(
        select(AlertDelivery.id).where(*_waiting(now), AlertDelivery.queued_at <= now - SETTLE).limit(1)
    ) is not None


def send_due_alerts(session_factory: sessionmaker, now: datetime) -> bool:
    """Sıradaki bildirimleri gönderir. E-posta servisi çalışmıyorsa False döner; kalanlar sonra denenir."""
    failures = 0
    with session_factory() as db:
        rows = db.scalars(
            select(AlertDelivery).where(*_waiting(now)).order_by(AlertDelivery.id)
            .options(selectinload(AlertDelivery.subscription).selectinload(AlertSubscription.service))
        ).all()
        groups: dict[int, list[AlertDelivery]] = defaultdict(list)
        for row in rows:
            groups[row.subscription_id].append(row)
        for sub_id, group in groups.items():
            if max(d.queued_at for d in group) > now - SETTLE:
                continue  # admin hâlâ onaylıyor olabilir
            if db.get(AlertSubscription, sub_id, populate_existing=True) is None:
                continue  # bu arada alarmını kapattı
            per_plan: dict[int, tuple[PricePoint, PricePoint]] = {}
            for d in group:
                first = per_plan.get(d.point.plan_id)
                per_plan[d.point.plan_id] = (first[0] if first else d.previous, d.point)
            changes = [(old, new) for old, new in per_plan.values() if old.amount != new.amount]
            sub = group[0].subscription
            try:
                if changes:
                    subject, body = _change_email(db, sub, changes, now)
                    send_email(sub.email, subject, body)
                    failures = 0
            except RecipientRefusedError as exc:
                logger.warning("Alarm adresi reddedildi, bildirim bırakıldı (%s): %s", mask_email(sub.email), exc)
            except EmailError as exc:
                db.rollback()  # gönderilmeyen e-postanın linkleri de kaydedilmez
                logger.error("Alarm e-postası gönderilemedi (%s): %s", mask_email(sub.email), exc)
                failures += 1
                if failures >= MAX_FAILURES:
                    return False
                continue
            for d in group:
                d.sent_at = now
            db.commit()
    return failures == 0


def stuck_alerts(db: Session, now: datetime) -> int:
    return db.scalar(select(func.count()).select_from(AlertDelivery).where(
        AlertDelivery.sent_at.is_(None), AlertDelivery.queued_at <= now - STUCK_AFTER
    )) or 0


def alert_stats(db: Session) -> tuple[list[tuple[Service, int]], int]:
    """(servis, açık alarm sayısı) listesi ve sırada bekleyen bildirim sayısı. Adresler listelenmez."""
    counts = db.execute(
        select(Service, func.count(AlertSubscription.id)).join(AlertSubscription, AlertSubscription.service_id == Service.id)
        .where(AlertSubscription.confirmed_at.is_not(None)).group_by(Service.id)
        .order_by(func.count(AlertSubscription.id).desc(), Service.name)
    ).all()
    waiting = db.scalar(select(func.count()).select_from(AlertDelivery).where(AlertDelivery.sent_at.is_(None))) or 0
    return [(s, n) for s, n in counts], waiting
