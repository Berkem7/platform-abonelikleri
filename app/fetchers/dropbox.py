"""Dropbox — iki resmi sayfa:

1. App Store Türkiye, uygulama içi satın almalar. Ürün adları dönemi açıkça yazar.
2. dropbox.com/plans?billing=monthly: Plus kartındaki "$11.99 / month". "Billed monthly" seçili olmalı ve
   kartta üstü çizili fiyat (kampanya) bulunmamalıdır. Yıllık toplam sayfada yazmadığı için okunmaz.
"""

import re
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, ParseError, PlanSpec, snippet
from app.models.enums import Channel, Currency, Period

_USD_MONTH = re.compile(r"^\$(\d+(?:\.\d{2})?) / month$")


class DropboxFetcher(AppStoreFetcher):
    service_slug = "dropbox"
    url = "https://apps.apple.com/tr/app/dropbox-cloud-file-storage/id327630330"
    extra_urls = ("https://www.dropbox.com/plans?billing=monthly",)
    optional_pages = {extra_urls[0]: ("plus-web",)}
    plans = (
        PlanSpec(key="plus-monthly", name="Plus", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="plus-yearly", name="Plus", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="plus-web", name="Plus", period=Period.MONTHLY, currency=Currency.USD),
    )
    products = {
        "plus-monthly": Product("Dropbox Plus - Monthly"),
        "plus-yearly": Product("Dropbox Plus - Annual"),
    }

    def parse_web(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        chosen = {i.attributes.get("value") for i in tree.css('input[type="radio"][checked]')}
        if chosen != {"monthly"}:
            raise ParseError('Dropbox: "Billed monthly" seçili değil; fiyatın dönemi belli değil.')
        titles = [t for t in tree.css('[data-testid="plan_name_test_id"]') if " ".join(t.text().split()) == "Plus"]
        if len(titles) != 1:
            raise ParseError(f"Dropbox Plus kartı {len(titles)} kez bulundu; tam olarak 1 bekleniyordu.")
        card = titles[0].parent  # fiyatı da içeren en küçük kapsayıcı: Plus kartı
        while card is not None and card.css_first('[data-testid="price_test_id"]') is None:
            card = card.parent
        prices = card.css('[data-testid="price_test_id"]') if card is not None else []
        if len(prices) != 1:
            return []
        if card.css_first('[data-testid="strikethrough_price_test_id"]') is not None:
            self.skip("plus-web", "Kartta kampanya var; kalıcı fiyat okunmadı.")
            return []
        match = _USD_MONTH.match(" ".join(prices[0].text().split()))
        if not match:
            return []
        return [FetchResult("plus-web", Decimal(match[1]).quantize(Decimal("0.01")), Currency.USD, Period.MONTHLY,
                            snippet(f"dropbox.com/plans Plus: {match[0]}"), url)]

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (store_url, store), (web_url, web) = pages
        return self.parse(store, store_url) + self.parse_optional(self.parse_web, (web_url, web))
