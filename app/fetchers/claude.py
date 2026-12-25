"""Claude — iki resmi sayfa (çok sayfalı okuyucu):

1. App Store Türkiye (apps.apple.com/tr/app/claude-by-anthropic/id6473753684): uygulama içi
   "Claude Pro - Monthly" → Pro, "Claude Max - Monthly" → Max, "Claude Ultra - Monthly" → Ultra
   (App Store, aylık, TL); "Claude Pro - Annual" → Pro (yıllık). Ürün adı dönemi açıkça yazar. Max 20x paketinin adı 30 Ekim 2026'da
   Ultra oldu (claude.com/changelog/ultra-plan); Max, Pro'nun 5 katı kullanımdır.
2. claude.com/pricing: Pro kartındaki <span data-plan="pro_monthly">$20</span> if billed monthly
   → Pro (web, aylık, USD). Yıllık indirimli "$17 per month" okunmaz.
"""

import re
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.app_store import NOT_LISTED, in_app_purchases
from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Channel, Currency, Period

APP_STORE_URL = "https://apps.apple.com/tr/app/claude-by-anthropic/id6473753684"
PRICING_URL = "https://claude.com/pricing"
APP_PRODUCTS = {
    "pro-app": "Claude Pro - Monthly",
    "max-app": "Claude Max - Monthly",
    "ultra-app": "Claude Ultra - Monthly",
    "pro-app-yearly": "Claude Pro - Annual",
}
_TRY = re.compile(r"^₺(\d{1,3}(?:\.\d{3})*,\d{2})$")
_USD = re.compile(r"^\$(\d+(?:\.\d{2})?)$")


def _text(node) -> str:
    return " ".join(node.text().replace("\xa0", " ").split())


class ClaudeFetcher(Fetcher):
    service_slug = "claude"
    url = APP_STORE_URL
    extra_urls = (PRICING_URL,)
    plans = (
        PlanSpec(key="pro-app", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="max-app", name="Max", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="ultra-app", name="Ultra", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-app-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-web", name="Pro", period=Period.MONTHLY, currency=Currency.USD),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        """Sadece App Store sayfası (tek sayfayla deneme)."""
        purchases = in_app_purchases(html, url)
        results = []
        for key, product in APP_PRODUCTS.items():
            prices = purchases.get(product, set())
            if len(prices) != 1 or not (match := _TRY.match(next(iter(prices)))):
                self.skip(key, NOT_LISTED if product not in purchases else f'"{product}" tek ve TL fiyatla bulunamadı.')
                continue
            results.append(FetchResult(key, parse_tr_amount(match[1]), Currency.TRY, self.spec(key).period,
                                       snippet(f"App Store uygulama içi: {product} {match[0]}"), url))
        return results

    def parse_web(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        spans = tree.css('span[data-plan="pro_monthly"]')
        if len(spans) != 1:
            raise ParseError(f'Web fiyatı (data-plan="pro_monthly") {len(spans)} kez bulundu; tam olarak 1 bekleniyordu.')
        price, sentence = _text(spans[0]), _text(spans[0].parent)
        match = _USD.match(price)
        if not match or f"{price} if billed monthly" not in sentence:
            self.skip("pro-web", f"Aylık web fiyatı kalıba uymuyor: {sentence[:80]!r}")
            return []
        return [FetchResult("pro-web", Decimal(match[1]).quantize(Decimal("0.01")), Currency.USD, Period.MONTHLY,
                            snippet(f"claude.com/pricing Pro: {price} if billed monthly"), url)]

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (store_url, store_html), (web_url, web_html) = pages
        return self.parse(store_html, store_url) + self.parse_web(web_html, web_url)
