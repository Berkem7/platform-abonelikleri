"""Alembic ortamı. Bağlantı bilgileri alembic.ini'den değil, .env ayarlarından okunur."""

from logging.config import fileConfig

from alembic import context

import app.models  # noqa: F401  (tüm modellerin metadata'ya kaydolması için)
from app.config import get_settings
from app.db import make_engine
from app.models.base import Base, UTCDateTime

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def render_item(type_, obj, autogen_context):
    """Migration'lar uygulama koduna bağımlı olmasın: UTCDateTime veritabanında düz DATETIME'dır."""
    if type_ == "type" and isinstance(obj, UTCDateTime):
        return "sa.DateTime()"
    return False


# Testler farklı bir veritabanı adı verebilir: config.attributes["db_name"]
db_name = config.attributes.get("db_name")


def run_migrations_offline() -> None:
    """SQL'i veritabanına bağlanmadan ekrana yazar (alembic upgrade head --sql)."""
    context.configure(
        url=get_settings().database_url(db_name),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        render_item=render_item,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(db_name)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            render_item=render_item,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
