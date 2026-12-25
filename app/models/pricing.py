"""Fiyat kayıtları, duyurulan zamlar ve döviz kurları."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Index, Numeric, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import MYSQL_TABLE_ARGS, Base, Money, UTCDateTime, str_enum, utcnow
from app.models.catalog import Plan
from app.models.enums import AnnouncementStatus, Currency, PriceStatus, SourceType


class PricePoint(Base):
    """Fiyatlar üzerine yazılmaz: her değişiklik yeni bir satırdır."""

    __tablename__ = "price_points"
    __table_args__ = (
        Index(None, "plan_id", "status", "effective_from"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    amount: Mapped[Decimal] = mapped_column(Money())
    currency: Mapped[Currency] = mapped_column(str_enum(Currency, "currency"))
    effective_from: Mapped[date | None] = mapped_column(Date)
    # Onaylanırken geçerlilik tarihi bilinmiyordu: sitede fiyat görünür ama bu fiyata bağlı
    # "son zam"/"son değişim" tarihi ve 1 yıllık değişim gösterilmez. Gerçek tarih bulununca
    # (Adım 13, Wayback) effective_from doldurulur ve bu alan false olur.
    effective_date_unknown: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Arşivden bulunan tarih: effective_from fiyatın ilk görüldüğü gündür, gerçek başlangıç daha önce olabilir
    # (sitede gün değil, ay veya ay aralığı yazar). old_price_seen_on: önceki fiyatın hâlâ görüldüğü son gün.
    date_is_latest: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    old_price_seen_on: Mapped[date | None] = mapped_column(Date)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    status: Mapped[PriceStatus] = mapped_column(
        str_enum(PriceStatus, "price_status"), default=PriceStatus.PENDING
    )
    source_type: Mapped[SourceType] = mapped_column(str_enum(SourceType, "source_type"))
    source_url: Mapped[str | None] = mapped_column(String(500))
    evidence_path: Mapped[str | None] = mapped_column(String(500))
    approved_by: Mapped[str | None] = mapped_column(String(254))
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    note: Mapped[str | None] = mapped_column(Text)

    plan: Mapped[Plan] = relationship(back_populates="price_points")


class Announcement(Base):
    """Resmi olarak duyurulmuş, henüz yürürlüğe girmemiş zam."""

    __tablename__ = "announcements"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    new_amount: Mapped[Decimal] = mapped_column(Money())
    effective_date: Mapped[date] = mapped_column(Date)
    source_url: Mapped[str] = mapped_column(String(500))
    status: Mapped[AnnouncementStatus] = mapped_column(
        str_enum(AnnouncementStatus, "announcement_status"), default=AnnouncementStatus.ANNOUNCED
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    plan: Mapped[Plan] = relationship()


class FxRate(Base):
    """TCMB'den alınan günlük USD/TRY kuru."""

    __tablename__ = "fx_rates"
    __table_args__ = MYSQL_TABLE_ARGS

    date: Mapped[date] = mapped_column(Date, primary_key=True)
    # Kur para tutarı değil; TCMB 4 ondalık yayınlar
    usd_try: Mapped[Decimal] = mapped_column(Numeric(10, 4, asdecimal=True))
