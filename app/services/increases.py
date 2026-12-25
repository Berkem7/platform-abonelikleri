"""Son zamlar listesi (/zamlar): tüm onaylı zamlar, en yeni önce."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from app.services.pricing import Increase, ServiceSummary
from app.timeutil import months_before, one_year_before

PAGE_SIZE = 50


class IncreasePeriod(StrEnum):
    DAYS_30 = "30-gun"
    MONTHS_6 = "6-ay"
    YEAR_1 = "1-yil"

    @property
    def label(self) -> str:
        return {
            IncreasePeriod.DAYS_30: "Son 30 gün",
            IncreasePeriod.MONTHS_6: "Son 6 ay",
            IncreasePeriod.YEAR_1: "Son 1 yıl",
        }[self]

    def since(self, today: date) -> date:
        if self is IncreasePeriod.DAYS_30:
            return date.fromordinal(today.toordinal() - 30)
        if self is IncreasePeriod.MONTHS_6:
            return months_before(today, 6)
        return one_year_before(today)

    @classmethod
    def parse(cls, value: str | None) -> "IncreasePeriod | None":
        try:
            return cls(value)
        except ValueError:
            return None  # geçersiz veya boş: tüm zamanlar


@dataclass(frozen=True)
class IncreaseRow:
    summary: ServiceSummary
    increase: Increase


def list_increases(
    summaries: list[ServiceSummary], today: date, period: IncreasePeriod | None = None
) -> list[IncreaseRow]:
    """Paket bazında tüm zamlar (en yeni önce; aynı günde büyük oran önce).

    Özetler sadece onaylı ve yürürlükteki fiyatları içerdiği için indirim, bekleyen,
    reddedilen ve ileri tarihli fiyatlar burada zaten yoktur.
    """
    since = period.since(today) if period else None
    rows = [
        IncreaseRow(summary, increase)
        for summary in summaries
        for plan_prices in summary.plans
        for increase in plan_prices.increases
        if since is None or increase.date >= since
    ]
    rows.sort(key=lambda r: (r.increase.date, r.increase.pct, r.increase.new.id), reverse=True)
    return rows


@dataclass(frozen=True)
class Page:
    items: list
    number: int
    total_pages: int

    @property
    def has_prev(self) -> bool:
        return self.number > 1

    @property
    def has_next(self) -> bool:
        return self.number < self.total_pages


def paginate(items: list, page: int | None, size: int = PAGE_SIZE) -> Page:
    total_pages = max(1, -(-len(items) // size))
    number = min(max(page or 1, 1), total_pages)
    start = (number - 1) * size
    return Page(items[start : start + size], number, total_pages)
