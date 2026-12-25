"""Grammarly — grammarly.com/plans. Türkiye dahil her ülkeye dolar fiyatı gösterir.

Sayfa verisindeki "proPlans" listesi okunur: periodMonths 1 (aylık) ve 12 (yıllık). Fiyat, normal fiyat ve yenileme
fiyatı aynı değilse kampanyadır, okunmaz.
"""

import json
from decimal import Decimal

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, snippet
from app.models.enums import Currency, Period

_MARK = '"proPlans":'
_KEYS = {1: "pro-monthly", 12: "pro-yearly"}


class GrammarlyFetcher(Fetcher):
    service_slug = "grammarly"
    url = "https://www.grammarly.com/plans"
    plans = (
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, currency=Currency.USD),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, currency=Currency.USD),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        start = html.find(_MARK)
        try:
            plans = json.JSONDecoder(parse_float=Decimal).raw_decode(html, start + len(_MARK))[0] if start >= 0 else None
        except ValueError as exc:
            raise ParseError("Grammarly plan verisi okunamadı.") from exc
        if not plans:
            raise ParseError("Grammarly plan verisi (proPlans) bulunamadı.")
        results: dict[str, FetchResult] = {}
        for plan in plans:
            key = _KEYS.get(plan.get("periodMonths"))
            if key is None:
                continue
            money = plan["priceMoney"]
            if money["currency"] != "USD" or key in results:
                raise ParseError("Grammarly Pro için beklenmeyen para birimi veya birden fazla fiyat.")
            if not money["value"] == plan["regularPriceMoney"]["value"] == plan["renewalPriceMoney"]["value"]:
                self.skip(key, "kampanyalı fiyat gösteriliyor")
                continue
            results[key] = FetchResult(key, Decimal(money["value"]).quantize(Decimal("0.01")), Currency.USD,
                                       self.spec(key).period, snippet(f"{plan['description']}: ${money['value']}"), url)
        return list(results.values())
