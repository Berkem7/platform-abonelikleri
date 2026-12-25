"""MyFitnessPal — myfitnesspal.com/tr/premium.

Sayfa verisinde iki ürün durur: monthlyPrice ve annualPrice. Her birinin TL tutarı currencyOptions.try içindedir;
sayfada görünen "₺26,99 / month" ve "₺129,99 / year" ile aynıdır. App Store'da aynı adla eski ve yeni fiyatlar
karışık durduğu için oradan okunmaz. "Premium+" Türkçe sayfada satılmıyor.
"""

from decimal import Decimal

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, snippet
from app.fetchers.next_data import next_data
from app.models.enums import Currency, Period

_KEYS = {"premium-monthly": "monthlyPrice", "premium-yearly": "annualPrice"}


class MyFitnessPalFetcher(Fetcher):
    service_slug = "myfitnesspal"
    url = "https://www.myfitnesspal.com/tr/premium"
    plans = (
        PlanSpec(key="premium-monthly", name="Premium", period=Period.MONTHLY),
        PlanSpec(key="premium-yearly", name="Premium", period=Period.YEARLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        props = next_data(html).get("props", {}).get("pageProps", {})
        results = []
        for key, field in _KEYS.items():
            price = props.get(field) or {}
            amount = price.get("currencyOptions", {}).get("try", {}).get("unitAmountDisplay")
            if amount is None or price.get("metadata", {}).get("tierIdentifier") != "premium":
                raise ParseError(f"MyFitnessPal sayfa verisinde TL fiyatı yok: {field}")
            results.append(FetchResult(key, Decimal(str(amount)).quantize(Decimal("0.01")), Currency.TRY,
                                       self.spec(key).period, snippet(f"MyFitnessPal {field}: {amount} TRY"), url))
        return results
