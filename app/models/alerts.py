"""Zam alarmı abonelikleri, e-postadaki linklerin anahtarları ve gönderim kuyruğu."""

import enum
from datetime import datetime

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import MYSQL_TABLE_ARGS, Base, UTCDateTime, str_enum, utcnow
from app.models.catalog import Service
from app.models.pricing import PricePoint


class TokenPurpose(enum.StrEnum):
    CONFIRM = "confirm"
    UNSUBSCRIBE = "unsubscribe"
    DELETE_ALL = "delete_all"


class AlertSubscription(Base):
    __tablename__ = "alert_subscriptions"
    __table_args__ = (
        UniqueConstraint("email", "service_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254))
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    # Boş: doğrulama linki henüz onaylanmadı, alarm çalışmaz
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    service: Mapped[Service] = relationship()


class AlertToken(Base):
    """E-postadaki link anahtarı. Kendisi saklanmaz, sadece SHA-256 özeti; tek kullanımlık ve sürelidir."""

    __tablename__ = "alert_tokens"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    purpose: Mapped[TokenPurpose] = mapped_column(str_enum(TokenPurpose, "alert_token_purpose"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    # "Tüm verilerimi sil" anahtarında boştur: tek bir alarma değil adrese aittir
    subscription_id: Mapped[int | None] = mapped_column(ForeignKey("alert_subscriptions.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)

    subscription: Mapped[AlertSubscription | None] = relationship()


class AlertDelivery(Base):
    """Onaylanan fiyat değişikliğinin bir alarma gönderimi. sent_at boşsa sırada bekler."""

    __tablename__ = "alert_deliveries"
    __table_args__ = (UniqueConstraint("subscription_id", "price_point_id"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(primary_key=True)
    subscription_id: Mapped[int] = mapped_column(ForeignKey("alert_subscriptions.id", ondelete="CASCADE"))
    price_point_id: Mapped[int] = mapped_column(ForeignKey("price_points.id"))
    previous_point_id: Mapped[int] = mapped_column(ForeignKey("price_points.id"))
    queued_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    subscription: Mapped[AlertSubscription] = relationship()
    point: Mapped[PricePoint] = relationship(foreign_keys=[price_point_id])
    previous: Mapped[PricePoint] = relationship(foreign_keys=[previous_point_id])
