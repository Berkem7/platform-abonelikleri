"""Tivibu — tivibu.com.tr/paketler, Tivibu GO web paketleri.

Her paket kutusunda ad (h3) ve "Aylık" / "Yıllık" seçenekleri var. Aylık düzenli fiyat okunur; üstü çizili
eski fiyat varsa o seçenek indirimlidir ve okunmaz (yıllık paketler bugün böyle).
"""

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_NAMES = {"Tivibu GO Süper Paket": "super", "Tivibu GO Sinema Paketi": "cinema"}


class TivibuFetcher(Fetcher):
    service_slug = "tivibu"
    url = "https://www.tivibu.com.tr/paketler"
    plans = (
        PlanSpec(key="super", name="GO Süper", period=Period.MONTHLY),
        PlanSpec(key="cinema", name="GO Sinema", period=Period.MONTHLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        results = []
        for option in LexborHTMLParser(html).css("li.priceSelect"):
            box = option.parent
            while box is not None and box.css_first("h3") is None:
                box = box.parent
            name = " ".join(box.css_first("h3").text().split()) if box is not None else ""
            title, price = option.css_first(".title"), option.css_first(".price")
            if name not in _NAMES or title is None or price is None or title.text().strip() != "Aylık":
                continue
            key = _NAMES[name]
            if option.css_first(".oldprice") is not None:
                self.skip(key, "Aylık fiyat indirimli görünüyor; düzenli fiyat bilinmiyor.")
                continue
            results.append(FetchResult(key, parse_tr_amount(price.text()), Currency.TRY, Period.MONTHLY,
                                       snippet(f"{name}: Aylık {price.text()}"), url))
        return results
