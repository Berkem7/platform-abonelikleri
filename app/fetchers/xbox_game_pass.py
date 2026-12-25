"""Xbox Game Pass — resmi Xbox Türkiye mağazası (xbox.com/tr-TR), Game Pass Ultimate ürün sayfası.

Sayfadaki yapılandırılmış veride dört paketin de ürün adı (productSummaries) ve TL fiyatı
(availabilitySummaries: listPrice, msrp, recurrencePrice) bulunur; tek sayfa yeter.
Ürün adı beklenenle aynı değilse, birden fazla satış seçeneği varsa veya üç tutar birbirini
tutmuyorsa (kampanya) o paket okunmaz.
"""

import json
from decimal import Decimal

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, snippet
from app.models.enums import Currency, Period

PRODUCTS = {
    "essential": ("CFQ7TTC0K5DJ", "Xbox Game Pass Essential"),
    "premium": ("CFQ7TTC0P85B", "Xbox Game Pass Premium"),
    "pc": ("CFQ7TTC0KGQ8", "PC Game Pass"),
    "ultimate": ("CFQ7TTC0KHS0", "Xbox Game Pass Ultimate"),
}


def embedded_objects(html: str, key: str) -> dict[str, dict]:
    """Sayfadaki tüm "key":{...} nesnelerini tek sözlükte birleştirir. Tutarlar Decimal okunur."""
    decoder = json.JSONDecoder(parse_float=Decimal)
    marker, merged, start = f'"{key}":', {}, 0
    while (found := html.find(marker, start)) != -1:
        start = found + len(marker)
        try:
            value, _ = decoder.raw_decode(html, start)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            merged.update(value)
    if not merged:
        raise ParseError(f"Mağaza verisi ({key}) bulunamadı (sayfa yapısı değişmiş olabilir).")
    return merged


def regular_prices(product: dict) -> list[Decimal]:
    """Ürünün satın alınabilir seçeneklerinin TL fiyatları. Kampanyalı veya TL dışı seçenek varsa boş liste."""
    prices = []
    for sku in product.values():
        for availability in sku.values():
            price = availability.get("price")
            if not price or "Purchase" not in availability.get("actions", ()):
                continue
            amounts = {Decimal(price.get(k) or 0) for k in ("listPrice", "msrp", "recurrencePrice")}
            if price.get("currency") != "TRY" or len(amounts) != 1:
                return []
            prices.append(amounts.pop().quantize(Decimal("0.01")))
    return prices


class XboxGamePassFetcher(Fetcher):
    service_slug = "xbox-game-pass"
    url = "https://www.xbox.com/tr-TR/games/store/xbox-game-pass-ultimate/CFQ7TTC0KHS0"
    plans = (
        PlanSpec(key="essential", name="Essential", period=Period.MONTHLY),
        PlanSpec(key="premium", name="Premium", period=Period.MONTHLY),
        PlanSpec(key="pc", name="PC Game Pass", period=Period.MONTHLY),
        PlanSpec(key="ultimate", name="Ultimate", period=Period.MONTHLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        titles, offers = embedded_objects(html, "productSummaries"), embedded_objects(html, "availabilitySummaries")
        results = []
        for key, (product_id, title) in PRODUCTS.items():
            if titles.get(product_id, {}).get("title") != title:
                continue
            prices = regular_prices(offers.get(product_id, {}))
            if len(prices) != 1:
                self.skip(key, f"{title}: tek ve kampanyasız TL fiyat yok ({len(prices)} seçenek).")
                continue
            results.append(FetchResult(key, prices[0], Currency.TRY, Period.MONTHLY,
                                       snippet(f"Xbox mağazası: {title} {prices[0]} TRY"), url))
        return results
