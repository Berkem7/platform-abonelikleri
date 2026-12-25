"""Storytel — resmi Türkiye sayfası (storytel.com/tr).

Öncelik yapılandırılmış veridir: sayfanın JSON-LD'sindeki "Storytel Türkiye Abonelik Planları"
(hasOfferCatalog) her ürün için fiyat türlerini ayrı verir:
  priceType RegularPrice (kalıcı) / SalePrice (kampanya, ör. "ilk 4 ay ₺164,99")
Bireysel aylık = kitlesi "Individual" olup RegularPrice'ı P1M (aylık) ve TRY olan tek ürün
(bugün "Unlimited", sku 7777). Kampanya fiyatı (SalePrice) asla okunmaz.

Ek doğrulama: aynı tutar görünen metinde "₺329.99 /ay" olarak geçmeli. Birden fazla aday ürün,
TRY olmayan para birimi veya görünen fiyatla uyuşmazlık → okunmaz.
"""

import json
from decimal import Decimal, InvalidOperation

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, snippet
from app.models.enums import Currency, Period

REGULAR = "https://schema.org/RegularPrice"


def _specs(product: dict) -> list[dict]:
    spec = (product.get("offers") or {}).get("priceSpecification") or []
    return [s for s in (spec if isinstance(spec, list) else [spec]) if isinstance(s, dict)]


def _catalog(tree) -> list[dict]:
    for script in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.text())
        except ValueError:
            continue
        for node in data.get("@graph", []) if isinstance(data, dict) else []:
            catalog = node.get("hasOfferCatalog") if isinstance(node, dict) else None
            if catalog:
                return [p for p in catalog.get("itemListElement", []) if isinstance(p, dict)]
    raise ParseError("Yapılandırılmış abonelik planları (hasOfferCatalog) bulunamadı.")


class StorytelFetcher(Fetcher):
    service_slug = "storytel"
    url = "https://www.storytel.com/tr"
    plans = (PlanSpec(key="bireysel", name="Bireysel", period=Period.MONTHLY),)

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        candidates = []
        for product in _catalog(tree):
            if (product.get("audience") or {}).get("audienceType") != "Individual":
                continue
            for spec in _specs(product):
                if spec.get("priceType") == REGULAR and spec.get("billingDuration") == "P1M":
                    candidates.append((product, spec))
        if len(candidates) != 1:
            self.skip("bireysel", f"Bireysel aylık kalıcı fiyatlı ürün {len(candidates)} tane; tam olarak 1 bekleniyordu.")
            return []
        product, spec = candidates[0]
        if spec.get("priceCurrency") != "TRY":
            self.skip("bireysel", f"Para birimi {spec.get('priceCurrency')!r}, TRY değil.")
            return []
        try:
            amount = Decimal(str(spec["price"])).quantize(Decimal("0.01"))
        except (InvalidOperation, KeyError) as exc:
            raise ParseError(f"Fiyat anlaşılamadı: {spec.get('price')!r}") from exc

        for node in tree.css("script, style, noscript"):
            node.decompose()
        visible = " ".join(tree.body.text(separator=" ").replace("\xa0", " ").split()) if tree.body else ""
        if f"₺{amount} /ay" not in visible:
            self.skip("bireysel", f"Yapılandırılmış fiyat (₺{amount}) görünen aylık fiyatla uyuşmuyor.")
            return []
        return [
            FetchResult(
                plan_key="bireysel",
                amount=amount,
                currency=Currency.TRY,
                period=Period.MONTHLY,
                raw_snippet=snippet(f'{product.get("name")} (sku {product.get("sku")}): RegularPrice P1M {amount} TRY'),
                page_url=url,
            )
        ]
