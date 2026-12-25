"""Coursera Plus — iki resmi sayfa:

1. App Store Türkiye (TL): "Coursera Plus" tek fiyatlıdır. Liste dönem yazmaz ama ABD App Store'unda aynı ürün
58,99 $'dır; Coursera'nın ABD aylık fiyatı 59 $'dır, yani bu aylık pakettir. Yıllık paket App Store'da satılmaz.
2. coursera.org/courseraplus: Türkiye'den açılınca da dolar fiyatı gösterir.

Yıllık: kampanya varken yazan "(regularly $239)" ile koşullardaki "renews on an annual basis for $239/year" aynı
olmalıdır; indirimli ilk yıl fiyatı ($119,50) okunmaz. Aylık: "ücretsiz deneme süresinin ardından $35/ay".
"""

import re
from decimal import Decimal

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, ParseError, PlanSpec, snippet
from app.fetchers.page_text import page_text
from app.models.enums import Channel, Currency, Period

_MONTHLY = re.compile(r"ücretsiz deneme süresinin ardından \$(\d+(?:[.,]\d{2})?)/ay")
_REGULAR = re.compile(r"\(regularly \$(\d+(?:\.\d{2})?)\)")
_RENEWAL = re.compile(r"renews on an annual basis for \$(\d+(?:\.\d{2})?)/year")


class CourseraPlusFetcher(AppStoreFetcher):
    service_slug = "coursera-plus"
    url = "https://apps.apple.com/tr/app/coursera-grow-your-career/id736535961"
    extra_urls = ("https://www.coursera.org/courseraplus",)
    optional_pages = {extra_urls[0]: ("monthly", "yearly")}
    products = {"app-monthly": Product("Coursera Plus")}
    plans = (
        PlanSpec(key="app-monthly", name="Coursera Plus", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="monthly", name="Coursera Plus", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="yearly", name="Coursera Plus", period=Period.YEARLY, currency=Currency.USD),
    )

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (url, html), web = pages
        return self.parse(html, url) + self.parse_optional(self.parse_web, web)

    def parse_web(self, html: str, url: str) -> list[FetchResult]:
        text = page_text(html)
        monthly, renewal, regular = (set(p.findall(text)) for p in (_MONTHLY, _RENEWAL, _REGULAR))
        if len(monthly) != 1 or len(renewal) != 1 or (regular and regular != renewal):
            raise ParseError("Coursera Plus fiyat cümleleri bulunamadı veya birbirini tutmuyor.")
        month, year = (Decimal(s.pop().replace(",", ".")).quantize(Decimal("0.01")) for s in (monthly, renewal))
        return [FetchResult("monthly", month, Currency.USD, Period.MONTHLY, snippet(f"deneme süresinin ardından ${month}/ay"), url),
                FetchResult("yearly", year, Currency.USD, Period.YEARLY, snippet(f"renews on an annual basis for ${year}/year"), url)]
