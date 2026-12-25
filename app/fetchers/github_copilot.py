"""GitHub Copilot — iki resmi sayfa:

1. App Store Türkiye (TL): Copilot Pro, Pro+ ve Max tek fiyatlıdır. Liste dönem yazmaz ama ABD App Store'unda aynı
ürünler 10,00 / 39,99 / 99,00 $'dır; bunlar GitHub'ın aylık fiyatlarıdır, yani TL fiyatlar da aylıktır.
2. github.com/features/copilot/plans: GitHub web'de her ülkeye dolar fiyatı gösterir. Karşılaştırma tablosundaki
"Pro $10 per month" satırları okunur.
"""

import re
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, ParseError, PlanSpec, snippet
from app.models.enums import Channel, Currency, Period

_PLAN = re.compile(r"(?<!\S)(Pro\+|Pro|Max) \$(\d+(?:\.\d{2})?) per month(?!\S)")


NAMES = ("Pro", "Pro+", "Max")


class GitHubCopilotFetcher(AppStoreFetcher):
    service_slug = "github-copilot"
    url = "https://apps.apple.com/tr/app/github/id1477376905"
    extra_urls = ("https://github.com/features/copilot/plans",)
    optional_pages = {extra_urls[0]: NAMES}
    plans = (
        PlanSpec(key="app-Pro", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="app-Pro+", name="Pro+", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="app-Max", name="Max", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="Pro", name="Pro", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="Pro+", name="Pro+", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="Max", name="Max", period=Period.MONTHLY, currency=Currency.USD),
    )
    products = {
        "app-Pro": Product("Copilot Pro"),
        "app-Pro+": Product("Copilot Pro+"),
        "app-Max": Product("Copilot Max"),
    }

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (url, html), web = pages
        return self.parse(html, url) + self.parse_optional(self.parse_web, web)

    def parse_web(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        for node in tree.css("script, style"):
            node.decompose()
        text = " ".join(tree.body.text(separator=" ").split()) if tree.body else ""
        found = dict.fromkeys((m[1], m[2], m[0]) for m in _PLAN.finditer(text))
        if not found:
            raise ParseError("Fiyat satırları bulunamadı (sayfa yapısı değişmiş olabilir).")
        return [FetchResult(name, Decimal(amount).quantize(Decimal("0.01")), Currency.USD, Period.MONTHLY,
                            snippet(row), url) for name, amount, row in found]
