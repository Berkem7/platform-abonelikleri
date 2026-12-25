"""Adobe Creative Cloud — Adobe Türkiye plan sayfasının kendi açık fiyat verisi.

adobe.com/tr/creativecloud/plans.html fiyatları iki açık kaynaktan yükler; okuyucu aynılarını kullanır:
1. Plan kartları (mas/io/fragment, tr_TR): kart adı → teklif kimliği.
2. Her teklif için fiyat (web_commerce_artifact, country=TR): KDV dahil TL tutar.
Adreslerdeki api_key gizli bir anahtar değildir; sayfanın her ziyaretçiye gönderdiği uygulama adıdır.

Kart artık başka bir teklifi gösteriyorsa, fiyat TL/KDV dahil değilse veya dönem değiştiyse okunmaz.
Fiyatlar "yıllık taahhüt, aylık ödeme" fiyatıdır (Adobe'nin sayfada gösterdiği tutar).
"""

import json
from decimal import Decimal

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, snippet
from app.models.enums import Currency, Period

PLANS_PAGE = "https://www.adobe.com/tr/creativecloud/plans.html"
_CLIENT = "api_key=wcms-commerce-ims-ro-user-milo"
CARDS_URL = f"https://www.adobe.com/mas/io/fragment?id=07f9729e-dc1f-4634-829d-7aa469bb0d33&{_CLIENT}&locale=tr_TR"
OFFERS = {
    "photo": ("Fotoğrafçılık", "MzCpF9nUi8rEzyW-9slEUwtRenS69PRW5fp84a93uK4"),
    "cc-pro": ("Creative Cloud Pro", "r_JXAnlFI7xD6FxWKl2ODvZriLYBoSL701Kd1hRyhe8"),
}


def _offer_url(offer_id: str) -> str:
    return (f"https://www.adobe.com/web_commerce_artifact?offer_selector_ids={offer_id}"
            f"&country=TR&locale=tr_TR&landscape=PUBLISHED&{_CLIENT}&language=MULT")


def _json(text: str) -> dict:
    try:
        return json.loads(text, parse_float=Decimal)
    except json.JSONDecodeError as exc:
        raise ParseError("Adobe fiyat verisi okunamadı (biçim değişmiş olabilir).") from exc


class AdobeCCFetcher(Fetcher):
    service_slug = "adobe-cc"
    url = CARDS_URL
    extra_urls = tuple(_offer_url(offer_id) for _, offer_id in OFFERS.values())
    public_pages = {u: PLANS_PAGE for u in (url, *extra_urls)}
    plans = tuple(PlanSpec(key=key, name=name, period=Period.MONTHLY) for key, (name, _) in OFFERS.items())

    def parse(self, html: str, url: str) -> list[FetchResult]:
        raise ParseError("Adobe okuyucusu kart ve fiyat sayfalarını birlikte ister.")

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        cards = [ref.get("value", {}).get("fields", {}) for ref in _json(pages[0][1]).get("references", {}).values()]
        results = []
        for (key, (title, offer_id)), (url, text) in zip(OFFERS.items(), pages[1:], strict=True):
            shown = [c for c in cards if c.get("cardTitle") == title and offer_id in (c.get("prices") or {}).get("value", "")]
            offers = [o for o in _json(text).get("resolvedOffers", []) if offer_id in o.get("offerSelectorIds", ())]
            if not shown or len(offers) != 1:
                continue
            offer, details = offers[0], offers[0].get("priceDetails", {})
            if (offer.get("priceInfo", {}).get("format", {}).get("currencyCode") != "TRY" or offer.get("term") != "MONTHLY"
                    or offer.get("commitment") != "YEAR" or not details.get("taxDisplay", "").startswith("TAX_INCLUSIVE")):
                continue
            if details.get("priceWithoutDiscount", details.get("price")) != details.get("price"):
                self.skip(key, f"{title}: kampanya fiyatı görünüyor; okunmadı.")
                continue
            amount = Decimal(details["price"]).quantize(Decimal("0.01"))
            results.append(FetchResult(key, amount, Currency.TRY, Period.MONTHLY,
                                       snippet(f"adobe.com/tr {title}: {amount} TRY/ay, KDV dahil (yıllık, aylık faturalandırma)"), url))
        return results
