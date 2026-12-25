"""Ortak model tabanı, tip yardımcıları ve tablo seçenekleri."""

import enum
from datetime import UTC, datetime

from sqlalchemy import DateTime, Enum, MetaData, Numeric
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

# Alembic migration'larında kısıt adları tutarlı olsun
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

MYSQL_TABLE_ARGS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_turkish_ci",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UTCDateTime(TypeDecorator):
    """Zamanı UTC olarak saklar, saat dilimli (aware) datetime olarak döndürür.

    Saat dilimsiz (naive) değer yazılmaya çalışılırsa hata verir; böylece
    yanlışlıkla yerel saat kaydedilemez.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Saat dilimi olmayan datetime kaydedilemez; UTC kullanın.")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=UTC)


def utcnow() -> datetime:
    return datetime.now(UTC)


def Money() -> Numeric:
    """Para alanları: DECIMAL(10,2), Python tarafında Decimal."""
    return Numeric(10, 2, asdecimal=True)


def str_enum(enum_cls: type[enum.StrEnum], name: str) -> Enum:
    """MySQL ENUM sütunu; veritabanında enum'un değerleri saklanır."""
    return Enum(
        enum_cls,
        name=name,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )
