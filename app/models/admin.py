"""Admin kullanıcıları ve oturumları."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import MYSQL_TABLE_ARGS, Base, UTCDateTime, str_enum, utcnow


class AdminUser(Base):
    __tablename__ = "admin_users"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))  # argon2
    totp_secret_encrypted: Mapped[str | None] = mapped_column(String(512))  # Fernet
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Başarısız girişlerde geçici kilit
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Son kabul edilen TOTP zaman adımı: aynı kod iki kez kullanılamaz
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=utcnow)

    sessions: Mapped[list["AdminSession"]] = relationship(
        back_populates="admin", cascade="all, delete-orphan", passive_deletes=True
    )


class SessionStage(StrEnum):
    PASSWORD_OK = "password_ok"  # şifre doğru, TOTP kodu bekleniyor (kısa süreli)
    ACTIVE = "active"  # tam giriş


class AdminSession(Base):
    """Sunucu tarafı oturum. Cookie'de rastgele anahtar, burada sadece SHA-256 özeti durur."""

    __tablename__ = "admin_sessions"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("admin_users.id", ondelete="CASCADE"))
    stage: Mapped[SessionStage] = mapped_column(str_enum(SessionStage, "session_stage"))
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)

    admin: Mapped[AdminUser] = relationship(back_populates="sessions")
