"""Test ortamı: ayrı test veritabanı, Alembic migration'ları ile kurulur.

Her test kendi işlemi (transaction) içinde çalışır ve sonunda geri alınır.
"""

import os
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

# .env'de gerçek gönderim (resend) açık olsa bile testler asla e-posta göndermez
os.environ["EMAIL_BACKEND"] = "memory"
# Testler gerçek yedek klasörüne yazmaz; yedek testleri kendi klasörünü kullanır
os.environ["BACKUP_ENABLED"] = "false"
# Testler art arda yüzlerce sayfa açar ve veriyi değiştirip hemen bakar; koruma kendi testlerinde denenir
os.environ["ALLOWED_HOSTS"] = "localhost,127.0.0.1,testserver"
os.environ["PAGE_RATE_LIMIT"] = "1000000"
os.environ["PAGE_CACHE_SECONDS"] = "0"

from app.config import BASE_DIR, get_settings  # noqa: E402
from app.db import make_engine  # noqa: E402


def alembic_config() -> Config:
    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.attributes["db_name"] = get_settings().test_db_name
    return cfg


def _drop_all_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for table in inspect(conn).get_table_names():
            conn.execute(text(f"DROP TABLE `{table}`"))  # isimler veritabanının kendisinden geliyor
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    settings = get_settings()
    if settings.test_db_name == settings.db_name:
        pytest.exit("TEST_DB_NAME, DB_NAME ile aynı olamaz: testler tabloları siler.", returncode=2)

    engine = make_engine(settings.test_db_name)
    try:
        with engine.connect():
            pass
    except OperationalError as exc:
        pytest.exit(
            f"Test veritabanına bağlanılamadı ({settings.test_db_name}). "
            f"MySQL çalışıyor mu, .env doğru mu?\n{exc.orig}",
            returncode=2,
        )

    # Temiz başlangıç: tablolar sadece migration ile oluşturulur
    _drop_all_tables(engine)
    command.upgrade(alembic_config(), "head")
    yield engine
    engine.dispose()


@pytest.fixture
def connection(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as conn:
        trans = conn.begin()
        yield conn
        trans.rollback()


@pytest.fixture
def db(connection: Connection) -> Iterator[Session]:
    # commit() çağrıları kayıt noktasına (savepoint) gider; test sonunda her şey geri alınır
    with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
        yield session
