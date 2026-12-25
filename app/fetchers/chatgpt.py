"""ChatGPT — iki resmi sayfa:

1. App Store Türkiye, uygulama içi satın almalar. Liste dönem yazmaz. "ChatGPT Plus" iki fiyatla geçer (aylık ve ~10 katı yıllık); küçük olan aylıktır.
Go, Pro 100, Pro 200 ve Pro 500 tek fiyatlıdır, aylık sayılır. Kredi paketleri okunmaz.
2. chatgpt.com/tr-TR/pricing: sayfa verisindeki Go ve Plus fiyatı (aylık, dolar).
"""

import re
from decimal import Decimal

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, PlanSpec, snippet
from app.models.enums import Channel, Currency, Period

WEB_PLANS = {"go-web": "chatgpt.go", "plus-web": "chatgpt.plus"}
_WEB_PRICE = re.compile(r'"priceToken":"([a-z0-9.]+)","description":"\s*/ ay"[^{}]*?"amount":"\$(\d+(?:\.\d{2})?)"')


class ChatGPTFetcher(AppStoreFetcher):
    service_slug = "chatgpt"
    url = "https://apps.apple.com/tr/app/chatgpt/id6448311069"
    extra_urls = ("https://chatgpt.com/tr-TR/pricing/",)
    optional_pages = {extra_urls[0]: ("go-web", "plus-web")}
    plans = (
        PlanSpec(key="go", name="Go", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="plus", name="Plus", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-100", name="Pro 100", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-200", name="Pro 200", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-500", name="Pro 500", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="plus-yearly", name="Plus", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="go-web", name="Go", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="plus-web", name="Plus", period=Period.MONTHLY, currency=Currency.USD),
    )
    products = {
        "go": Product("ChatGPT Go"),
        "plus": Product("ChatGPT Plus", "monthly"),
        "pro-100": Product("ChatGPT Pro 100"),
        "pro-200": Product("ChatGPT Pro 200"),
        "pro-500": Product("ChatGPT Pro 500"),
        "plus-yearly": Product("ChatGPT Plus", "yearly"),
    }

    def parse_web(self, html: str, url: str) -> list[FetchResult]:
        prices = {(token, amount) for token, amount in _WEB_PRICE.findall(html)}
        return [FetchResult(key, Decimal(amount).quantize(Decimal("0.01")), Currency.USD, Period.MONTHLY,
                            snippet(f"chatgpt.com/pricing {token}: ${amount} / ay"), url)
                for key, wanted in WEB_PLANS.items() for token, amount in sorted(prices) if token == wanted]

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (store_url, store), (web_url, web) = pages
        return self.parse(store, store_url) + self.parse_optional(self.parse_web, (web_url, web))
