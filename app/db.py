"""MySQL bağlantısı ve oturum yönetimi."""

from collections.abc import Iterator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


def make_engine(db_name: str | None = None) -> Engine:
    engine = create_engine(
        get_settings().database_url(db_name),
        pool_pre_ping=True,  # kopmuş bağlantıları kullanmadan önce yeniler
        pool_recycle=3600,
        # FastAPI aynı anda en çok 40 iş yapar; bağlantı sayısı daha az olursa yoğunlukta istekler 30 sn bekleyip hata verir
        pool_size=20,
        max_overflow=20,
        # MySQL cevap vermezse sayfa asılı kalmasın (okuma süresi, 50 sn'lik kilit beklemesinden uzun olmalı)
        connect_args={"connect_timeout": 5, "read_timeout": 60, "write_timeout": 60},
    )

    @event.listens_for(engine, "connect")
    def _set_session_defaults(dbapi_conn, _record):
        # Tüm zamanlar UTC saklanır; bağlantının saat dilimi de UTC olsun
        with dbapi_conn.cursor() as cur:
            cur.execute("SET time_zone = '+00:00'")
            cur.execute("SET NAMES utf8mb4 COLLATE utf8mb4_turkish_ci")

    return engine


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI bağımlılığı: istek başına bir oturum."""
    with SessionLocal() as session:
        yield session
