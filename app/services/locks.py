"""Aynı servis için iki kontrol aynı anda çalışmasın: MySQL adlandırılmış kilidi (GET_LOCK).

Kilit veritabanı sunucusunda tutulur; böylece işçi süreci, elle çalıştırılan komut ve ileride
web'den tetiklenen kontroller birbirini görür. Kilidi tutan süreç çökerse bağlantı kapanır ve
MySQL kilidi kendiliğinden bırakır.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, text


class ServiceBusy(Exception):
    """Bu servis için başka bir kontrol zaten çalışıyor."""


def lock_name(engine: Engine, service_id: int) -> str:
    # Veritabanı adı dahil: test ve geliştirme veritabanları aynı sunucuda birbirini kilitlemesin
    return f"{engine.url.database}:check:{service_id}"[:64]  # MySQL kilit adı en fazla 64 karakter


@contextmanager
def service_lock(engine: Engine, service_id: int) -> Iterator[None]:
    """Kilidi beklemeden almaya çalışır; alınamazsa ServiceBusy. Kilit ayrı bir bağlantıda tutulur."""
    name = lock_name(engine, service_id)
    with engine.connect() as conn:
        if conn.execute(text("SELECT GET_LOCK(:name, 0)"), {"name": name}).scalar() != 1:
            raise ServiceBusy("Bu servis için başka bir kontrol zaten çalışıyor.")
        try:
            yield
        finally:
            conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})
