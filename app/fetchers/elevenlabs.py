"""ElevenLabs — iki resmi sayfa (çok sayfalı okuyucu):

1. App Store Türkiye: "Creator Annual" → Creator yıllık (TL). "Creator Monthly" iki fiyatla geçer
   (22.12.2026: 999,99 ve 1.199,99 ₺) ve hangisinin güncel olduğu yazmadığı için okunmaz.
2. elevenlabs.io/pricing: paket kartında "Billed yearly, $60 a year · regular price $6, now $5 /mo".
   Aylık fiyat = "regular price", yıllık = "a year" tutarı (USD). "$1 first month" süreli tekliftir, okunmaz;
   teklif varken yazan "Then $6 per month" aylık fiyatla aynı olmalıdır.
"""

import re
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, ParseError, PlanSpec, snippet
from app.models.enums import Channel, Currency, Period

PRICING_URL = "https://elevenlabs.io/pricing"
_USD = r"\$(\d+(?:\.\d{2})?)"
_THEN = re.compile(rf"Then {_USD} per month")
_YEAR = re.compile(rf"Billed yearly, {_USD} a year regular price {_USD} , now {_USD} /mo")


class ElevenLabsFetcher(AppStoreFetcher):
    service_slug = "elevenlabs"
    url = "https://apps.apple.com/tr/app/elevenlabs-ai-voice-generator/id6743162587"
    extra_urls = (PRICING_URL,)
    plans = (
        PlanSpec(key="starter-monthly", name="Starter", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="starter-yearly", name="Starter", period=Period.YEARLY, currency=Currency.USD),
        PlanSpec(key="creator-monthly", name="Creator", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="creator-yearly", name="Creator", period=Period.YEARLY, currency=Currency.USD),
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, currency=Currency.USD),
        PlanSpec(key="creator-app-yearly", name="Creator", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "creator-app-yearly": Product("Creator Annual"),
    }

    def parse_web(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        results = []
        for name in ("Starter", "Creator", "Pro"):
            text = self._card(tree, name)
            year, then = _YEAR.findall(text), _THEN.findall(text)
            if len(year) != 1 or (then and then != [year[0][1]]):
                raise ParseError(f"{name} kartındaki fiyat kalıba uymuyor: {text[:120]!r}")
            for period, amount in ((Period.MONTHLY, year[0][1]), (Period.YEARLY, year[0][0])):
                results.append(FetchResult(f"{name.lower()}-{period.value}", Decimal(amount).quantize(Decimal("0.01")),
                                           Currency.USD, period, snippet(f"{name}: {text}"), url))
        return results

    @staticmethod
    def _card(tree: LexborHTMLParser, name: str) -> str:
        """Paket adını taşıyan başlıktan, yıllık fiyatı da içeren en yakın kutunun yazısı."""
        cards = set()
        for heading in tree.css("h3"):
            if heading.text(strip=True) != name:
                continue
            box = heading.parent
            while box is not None and "Billed yearly" not in box.text():
                box = box.parent
            if box is not None and len(box.css("h3")) == 1:
                cards.add(" ".join(box.text(separator=" ").split()))
        if len(cards) != 1:
            raise ParseError(f"{name} fiyat kartı {len(cards)} kez bulundu; tam olarak 1 bekleniyordu.")
        return cards.pop()

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (store_url, store_html), (web_url, web_html) = pages
        return self.parse(store_html, store_url) + self.parse_optional(self.parse_web, (web_url, web_html))
