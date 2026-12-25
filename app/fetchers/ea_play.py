"""EA Play — iki resmi sayfa:

1. Xbox Türkiye mağazasındaki EA Play ürünü: aylık ve yıllık TL fiyat (yapılandırılmış veri). İki
   seçeneğin dönemi veride yazmaz; küçük tutar ancak sayfada "219,99 ₺/ay" diye görünüyorsa aylık,
   diğeri yıllık sayılır.
2. ea.com/ea-play: EA Play Pro (sadece bilgisayar). EA'nın sitesi Türkiye'ye de dolar gösterir.
"""

import re
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, PlanSpec, parse_tr_amount, snippet
from app.fetchers.xbox_game_pass import embedded_objects, regular_prices
from app.models.enums import Currency, Period

PRODUCT_ID = "CFQ7TTC0K5DH"
_MONTHLY = re.compile(r"(\d{1,3}(?:\.\d{3})*,\d{2})\s*₺/ay")
_USD = re.compile(r"^\$(\d+\.\d{2})$")


class EAPlayFetcher(Fetcher):
    service_slug = "ea-play"
    url = "https://www.xbox.com/tr-TR/games/store/ea-play/CFQ7TTC0K5DH"
    extra_urls = ("https://www.ea.com/ea-play",)
    optional_pages = {extra_urls[0]: ("pro-monthly", "pro-yearly")}
    plans = (
        PlanSpec(key="play-monthly", name="EA Play", period=Period.MONTHLY),
        PlanSpec(key="play-yearly", name="EA Play", period=Period.YEARLY),
        PlanSpec(key="pro-monthly", name="EA Play Pro", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="pro-yearly", name="EA Play Pro", period=Period.YEARLY, currency=Currency.USD),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        if embedded_objects(html, "productSummaries").get(PRODUCT_ID, {}).get("title") != "EA Play":
            return []
        prices = sorted(regular_prices(embedded_objects(html, "availabilitySummaries").get(PRODUCT_ID, {})))
        body = LexborHTMLParser(html).body
        monthly = {parse_tr_amount(m) for m in _MONTHLY.findall(body.text(separator=" "))} if body else set()
        if len(prices) != 2 or monthly != {prices[0]}:
            return []
        return [
            FetchResult("play-monthly", prices[0], Currency.TRY, Period.MONTHLY,
                        snippet(f"Xbox mağazası: EA Play {prices[0]} TRY/ay"), url),
            FetchResult("play-yearly", prices[1], Currency.TRY, Period.YEARLY,
                        snippet(f"Xbox mağazası: EA Play 12 aylık {prices[1]} TRY"), url),
        ]

    def parse_pro(self, html: str, url: str) -> list[FetchResult]:
        pro = next((v for v in embedded_objects(html, "subscriptionInfo").values()
                    if isinstance(v, dict) and v.get("name") == "EA Play Pro"), {})
        results = []
        for key, term, period in (("pro-monthly", "MONTHLY", Period.MONTHLY), ("pro-yearly", "ANNUAL", Period.YEARLY)):
            price = pro.get(term, {}).get("price", {})
            match = _USD.match(price.get("displayTotal", ""))
            if match and price.get("currency") == "USD":  # displayTotal: indirimsiz fiyat
                results.append(FetchResult(key, Decimal(match[1]), Currency.USD, period,
                                           snippet(f"ea.com EA Play Pro {term}: {match[0]}"), url))
        return results

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (store_url, store), (ea_url, ea) = pages
        return self.parse(store, store_url) + self.parse_optional(self.parse_pro, (ea_url, ea))
