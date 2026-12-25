"""PlayStation Plus — playstation.com/tr-tr/ps-plus/.

Fiyatlar sayfanın <body data-product-info="..."> verisindeki "skus" listesinde yapılandırılmış olarak
durur: ad ("PlayStation Plus Essential: 1 Aylık"), price ve priceCurrency "TRY". Sayfadaki açıklama
metninde geçen tutar eski olabildiği için kullanılmaz. 3 aylık paketler için veritabanında dönem yok, okunmaz.
"""

import json
import re
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, snippet
from app.models.enums import Currency, Period

_NAME = re.compile(r"^PlayStation Plus (Essential|Extra|Deluxe): (1|12) Aylık(?: Abonelik)?$")
_PERIODS = {"1": Period.MONTHLY, "12": Period.YEARLY}


class PSPlusFetcher(Fetcher):
    service_slug = "ps-plus"
    url = "https://www.playstation.com/tr-tr/ps-plus/"
    plans = tuple(
        PlanSpec(key=f"{tier.lower()}-{period.value}", name=tier, period=period)
        for tier in ("Essential", "Extra", "Deluxe") for period in (Period.MONTHLY, Period.YEARLY)
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        body = LexborHTMLParser(html).css_first("body[data-product-info]")
        try:
            skus = json.loads(body.attributes["data-product-info"], parse_float=Decimal)["skus"] if body else None
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ParseError(f"PlayStation paket verisi okunamadı: {exc!r}") from exc
        if not isinstance(skus, list):
            raise ParseError("PlayStation sayfasında paket verisi bulunamadı.")
        results = []
        for sku in skus:
            match = _NAME.match(sku.get("name") or "")
            price = sku.get("price")
            if not match or isinstance(price, bool) or not isinstance(price, (int, Decimal)):
                continue
            currency = sku.get("priceCurrency")
            if currency != Currency.TRY:
                raise ParseError(f"PlayStation para birimi {currency!r}, TRY bekleniyordu.")
            period = _PERIODS[match[2]]
            results.append(FetchResult(f"{match[1].lower()}-{period.value}", Decimal(price).quantize(Decimal("0.01")),
                                       Currency.TRY, period, snippet(f"{sku['name']}: {price} TRY"), url))
        return results
