"""Uber One — uber.com/tr/tr/uber-one (resmi Türkiye sayfası).

Okunan cümle: "Aylık TRY 249.99 veya yıllık TRY 2499.9 karşılığında kaydolun." Sayfadaki "Sadece 249,99 TL/ay" ile
aynı olmalıdır; değilse fiyat okunmaz.
"""

import re
from decimal import Decimal

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.fetchers.page_text import page_text
from app.models.enums import Currency, Period

_BOTH = re.compile(r"Aylık TRY (\d+(?:\.\d{1,2})?) veya yıllık TRY (\d+(?:\.\d{1,2})?) karşılığında kaydolun")
_MONTHLY = re.compile(r"Sadece ([\d.]+(?:,\d{2})?) TL/ay karşılığında üye olun")


class UberOneFetcher(Fetcher):
    service_slug = "uber-one"
    url = "https://www.uber.com/tr/tr/uber-one/"
    plans = (
        PlanSpec(key="monthly", name="Uber One", period=Period.MONTHLY),
        PlanSpec(key="yearly", name="Uber One", period=Period.YEARLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        text = page_text(html)
        pairs, checks = set(_BOTH.findall(text)), {parse_tr_amount(m) for m in _MONTHLY.findall(text)}
        if len(pairs) != 1:
            raise ParseError(f"Uber One fiyat cümlesi {len(pairs)} farklı biçimde bulundu; tam olarak 1 bekleniyordu.")
        monthly, yearly = (Decimal(a).quantize(Decimal("0.01")) for a in pairs.pop())
        if checks != {monthly}:
            raise ParseError("Uber One sayfasındaki iki aylık fiyat birbirini tutmuyor.")
        note = snippet(f"Aylık TRY {monthly} veya yıllık TRY {yearly} karşılığında kaydolun")
        return [FetchResult("monthly", monthly, Currency.TRY, Period.MONTHLY, note, url),
                FetchResult("yearly", yearly, Currency.TRY, Period.YEARLY, note, url)]
