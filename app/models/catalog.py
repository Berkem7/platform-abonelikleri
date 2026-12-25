"""Kategoriler, servisler ve paketler."""

from sqlalchemy import Boolean, Column, ForeignKey, Integer, String, Table, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import MYSQL_TABLE_ARGS, Base, str_enum
from app.models.enums import Channel, CheckMode, Currency, Period

# Bir servisin ana kategorisi dışında listelendiği ek kategoriler (ör. Amazon Prime → Dizi & Film)
service_extra_categories = Table(
    "service_extra_categories",
    Base.metadata,
    Column("service_id", ForeignKey("services.id", ondelete="CASCADE"), primary_key=True),
    Column("category_id", ForeignKey("categories.id", ondelete="CASCADE"), primary_key=True),
    **MYSQL_TABLE_ARGS,
)


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    color: Mapped[str] = mapped_column(String(7))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    services: Mapped[list["Service"]] = relationship(back_populates="category")


class Service(Base):
    __tablename__ = "services"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(150))
    initials: Mapped[str] = mapped_column(String(4))
    official_url: Mapped[str | None] = mapped_column(String(500))
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    check_mode: Mapped[CheckMode] = mapped_column(
        str_enum(CheckMode, "check_mode"), default=CheckMode.AUTO
    )

    category: Mapped[Category] = relationship(back_populates="services")
    extra_categories: Mapped[list[Category]] = relationship(secondary=service_extra_categories)
    plans: Mapped[list["Plan"]] = relationship(back_populates="service")


class Plan(Base):
    __tablename__ = "plans"
    __table_args__ = (
        UniqueConstraint("service_id", "name", "period", "channel"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    name: Mapped[str] = mapped_column(String(150))
    period: Mapped[Period] = mapped_column(str_enum(Period, "period"))
    channel: Mapped[Channel] = mapped_column(str_enum(Channel, "channel"))
    currency: Mapped[Currency] = mapped_column(str_enum(Currency, "currency"))
    # Kanala özel kaynak adresi (ör. App Store TR sayfası). Boşsa servisin official_url'i kullanılır.
    source_url: Mapped[str | None] = mapped_column(String(500))
    notes: Mapped[str | None] = mapped_column(Text)
    # Sitede paketin yanında yazan dipnot (ör. "YouTube Premium dahil"); notes ise sadece admin'e görünür
    public_note: Mapped[str | None] = mapped_column(String(300))
    # Fiyatı giriş isteyen sayfada olduğu için otomatik okunamayan paket; özet e-postada ayrıca yazılır
    manual_check: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    service: Mapped[Service] = relationship(back_populates="plans")
    price_points: Mapped[list["PricePoint"]] = relationship(back_populates="plan")
