"""Saat dilimi yardımcıları: zamanlar UTC saklanır, Europe/Istanbul gösterilir."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

ISTANBUL = ZoneInfo("Europe/Istanbul")
MONTHS_FULL = (
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
)


def to_istanbul(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("Saat dilimi olmayan datetime çevrilemez; UTC kullanın.")
    return dt.astimezone(ISTANBUL)


def now_istanbul() -> datetime:
    return datetime.now(UTC).astimezone(ISTANBUL)


def today_istanbul() -> date:
    return now_istanbul().date()


def parse_tr_date(text: str) -> date:
    """'12 Şubat 2026' → date. Tarih değilse ValueError."""
    day, month, year = text.split()
    return date(int(year), MONTHS_FULL.index(month) + 1, int(day))


def one_year_before(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 Şubat
        return day.replace(year=day.year - 1, day=28)


def months_before(day: date, months: int) -> date:
    """Takvim ayı olarak geri gider; ayın son günü taşarsa ayın son gününe çeker (31 Mart - 1 ay → 28/29 Şubat)."""
    total = day.year * 12 + (day.month - 1) - months
    year, month = divmod(total, 12)
    month += 1
    for d in (day.day, 30, 29, 28):
        try:
            return date(year, month, d)
        except ValueError:
            continue
    raise AssertionError("unreachable")
