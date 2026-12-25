"""Strava — iki resmi sayfa:

1. App Store Türkiye (TL): "Strava Subscription" iki fiyatla geçer; küçük olan aylık, büyük olan yıllıktır. Liste dönem
yazmaz ama ABD App Store'unda aynı ürün 11,99 / 79,99 $'dır ve bunlar Strava'nın ABD aylık / yıllık fiyatıdır.
Yıllık, aylığın 10 katı değil yaklaşık 6 katıdır (strava.com/pricing'de 4,99 ve 29,99 $).
2. strava.com/pricing (dolar): "Türkiye Aboneler, ayda $4,99 veya yılda $29,99 ödemesi yaparlar." Başında Türkiye
yazmayan fiyat okunmaz.
"""

import re
from decimal import Decimal

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.fetchers.page_text import page_text
from app.models.enums import Channel, Currency, Period

_PRICE = re.compile(r"Türkiye Aboneler, ayda \$(\d+,\d{2}) veya yılda \$(\d+,\d{2}) ödemesi yaparlar")
_RATIO = (Decimal(5), Decimal(8))


class StravaFetcher(AppStoreFetcher):
    service_slug = "strava"
    url = "https://apps.apple.com/tr/app/strava-run-bike-walk/id426826309"
    extra_urls = ("https://www.strava.com/pricing",)
    optional_pages = {extra_urls[0]: ("monthly", "yearly")}
    plans = (
        PlanSpec(key="app-monthly", name="Strava", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="app-yearly", name="Strava", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="monthly", name="Strava", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="yearly", name="Strava", period=Period.YEARLY, currency=Currency.USD),
    )
    products = {
        "app-monthly": Product("Strava Subscription", "monthly", _RATIO),
        "app-yearly": Product("Strava Subscription", "yearly", _RATIO),
    }

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (url, html), web = pages
        return self.parse(html, url) + self.parse_optional(self.parse_web, web)

    def parse_web(self, html: str, url: str) -> list[FetchResult]:
        found = {(m[1], m[2], m[0]) for m in _PRICE.finditer(page_text(html))}
        if len(found) != 1:
            raise ParseError("Strava sayfasında Türkiye fiyat cümlesi bulunamadı.")
        monthly, yearly, row = found.pop()
        return [FetchResult("monthly", parse_tr_amount(monthly), Currency.USD, Period.MONTHLY, snippet(row), url),
                FetchResult("yearly", parse_tr_amount(yearly), Currency.USD, Period.YEARLY, snippet(row), url)]
