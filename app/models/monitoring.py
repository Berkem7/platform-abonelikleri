"""Kontrol kayıtları ve kullanıcı bildirimleri."""

from datetime import datetime

from sqlalchemy import JSON, Boolean, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import MYSQL_TABLE_ARGS, Base, UTCDateTime, str_enum, utcnow
from app.models.catalog import Service
from app.models.enums import CheckResult, CheckTrigger


class CheckRun(Base):
    __tablename__ = "check_runs"
    __table_args__ = (
        Index(None, "service_id", "started_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    trigger: Mapped[CheckTrigger] = mapped_column(str_enum(CheckTrigger, "check_trigger"))
    # Kontrol sürerken boştur
    result: Mapped[CheckResult | None] = mapped_column(str_enum(CheckResult, "check_result"))
    message: Mapped[str | None] = mapped_column(Text)
    # {"read": [fiyatı gerçekten okunan paketlerin id'leri], "changes": [{"price_id": kesinleşen yeni fiyat, "old": "49.99"}]}
    details: Mapped[dict | None] = mapped_column(JSON)

    service: Mapped[Service] = relationship()


class NewsAlert(Base):
    """Başlığında servisin zam haberi geçen haber. Haberdeki fiyat saklanmaz ve kullanılmaz."""

    __tablename__ = "news_alerts"
    __table_args__ = (UniqueConstraint("service_id", "url_hash"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    title: Mapped[str] = mapped_column(String(300))
    url: Mapped[str] = mapped_column(String(500))
    url_hash: Mapped[str] = mapped_column(String(64))
    found_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # False: aynı servis için kısa süre önce uyarı gittiği için sadece kaydedildi
    notified: Mapped[bool] = mapped_column(Boolean)

    service: Mapped[Service] = relationship()


class JobMark(Base):
    """Seyrek işlerin son yapıldığı an; işçi süreci yeniden başlasa da iş tekrarlanmaz."""

    __tablename__ = "job_marks"
    __table_args__ = MYSQL_TABLE_ARGS

    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    done_at: Mapped[datetime] = mapped_column(UTCDateTime)


class UserReport(Base):
    __tablename__ = "user_reports"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    # Boşsa bildirim sitede olmayan bir abonelik içindir; adı missing_name'dedir
    service_id: Mapped[int | None] = mapped_column(ForeignKey("services.id"))
    missing_name: Mapped[str | None] = mapped_column(String(80))
    message: Mapped[str] = mapped_column(Text)
    screenshot_path: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    handled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    service: Mapped[Service | None] = relationship()
