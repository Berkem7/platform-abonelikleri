"""Notion — iki resmi sayfa:

1. App Store Türkiye, uygulama içi satın almalar. Ürün adları dönemi açıkça yazar.
   "Notion Business" dönem yazmaz, iki fiyatla geçer (aylık ve ~10 katı yıllık).
2. notion.com/pricing: sayfa verisindeki güncel ("current") Plus ve Business dolar fiyatları (sent olarak yazılır;
   yıllık olan bir yılın toplamıdır). Kartta görünen $10 yıllık ödemenin aylık karşılığıdır, okunmaz.
"""

import re
from decimal import Decimal

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, PlanSpec, snippet
from app.models.enums import Channel, Currency, Period

WEB_PLANS = {("plus", "month"): "plus-web", ("plus", "year"): "plus-web-yearly",
             ("business", "month"): "business-web", ("business", "year"): "business-web-yearly"}
_WEB_PRICE = re.compile(
    r'"product":"(plus|business)","billing_interval":"(month|year)","currency":"USD","unit_amount":(\d+),"state":"current"'
)


class NotionFetcher(AppStoreFetcher):
    service_slug = "notion"
    url = "https://apps.apple.com/tr/app/notion-notes-tasks-ai/id1232780281"
    extra_urls = ("https://www.notion.com/pricing",)
    optional_pages = {extra_urls[0]: tuple(WEB_PLANS.values())}
    plans = (
        PlanSpec(key="plus-monthly", name="Plus", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="plus-yearly", name="Plus", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="business-monthly", name="Business", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="business-yearly", name="Business", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="plus-web", name="Plus", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="plus-web-yearly", name="Plus", period=Period.YEARLY, currency=Currency.USD),
        PlanSpec(key="business-web", name="Business", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="business-web-yearly", name="Business", period=Period.YEARLY, currency=Currency.USD),
    )
    products = {
        "plus-monthly": Product("Notion – Plus Monthly"),
        "plus-yearly": Product("Notion – Plus Yearly"),
        "business-monthly": Product("Notion Business", "monthly"),
        "business-yearly": Product("Notion Business", "yearly"),
    }

    def parse_web(self, html: str, url: str) -> list[FetchResult]:
        results = []
        for product, interval, cents in sorted(set(_WEB_PRICE.findall(html))):
            key = WEB_PLANS[product, interval]
            results.append(FetchResult(key, (Decimal(cents) / 100).quantize(Decimal("0.01")), Currency.USD, self.spec(key).period,
                                       snippet(f"notion.com/pricing {product} ({interval}): {cents} sent (USD)"), url))
        return results

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (store_url, store), (web_url, web) = pages
        return self.parse(store, store_url) + self.parse_optional(self.parse_web, (web_url, web))
