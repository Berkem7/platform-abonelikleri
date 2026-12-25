"""CapCut — capcut.com/tr-tr/pricing (TL fiyatlı resmi sayfa).

Sayfa verisindeki ürün kimliği dönemi yazar: "capcut_pro_onemonth" / "capcut_pro_oneyear".
Ultra'nın kimliğinde "discount" geçtiği için kalıcı fiyat olduğu belli değildir, okunmaz; Team ekip paketidir.
"""

import re
from decimal import Decimal

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, snippet
from app.models.enums import Currency, Period

_PRODUCTS = {"capcut_pro_onemonth": ("pro-monthly", "ay"), "capcut_pro_oneyear": ("pro-yearly", "yıl")}
_PRICE = re.compile(
    r'"(capcut_pro_one(?:month|year))","skuId":"[^"]*","apiLevel":"vip","title":"Pro","description":"[^"]*",'
    r'"price":\{"currency":"([A-Z]+)","amount":"(\d+(?:\.\d{1,2})?)","cycle":"(?:\\u002F|/)([^"]+)"([^}]*)\}'
)


class CapCutFetcher(Fetcher):
    service_slug = "capcut"
    url = "https://www.capcut.com/tr-tr/pricing"
    plans = (
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        results: dict[str, FetchResult] = {}
        for product, currency, amount, cycle, extra in set(_PRICE.findall(html)):
            key, expected = _PRODUCTS[product]
            if currency != "TRY" or cycle != expected or key in results:
                raise ParseError(f"CapCut {product} beklenen gibi değil: {currency} {amount} /{cycle}")
            if extra:  # eski fiyat, indirim gibi ek alan: kampanya olabilir
                self.skip(key, "fiyatın yanında ek bilgi var, kampanya olabilir")
                continue
            results[key] = FetchResult(key, Decimal(amount).quantize(Decimal("0.01")), Currency.TRY, self.spec(key).period,
                                       snippet(f"Pro TRY {amount} /{cycle}"), url)
        if not results and not getattr(self, "skip_reasons", None):
            raise ParseError("CapCut sayfasında Pro paketinin fiyatı bulunamadı.")
        return list(results.values())
