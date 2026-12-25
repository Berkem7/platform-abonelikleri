"""GeForce NOW ve Ubisoft+ — gameplus.com.tr (GAME+: ikisinin de Türkiye'deki resmi satıcısı).

Paketler sayfa verisinde durur: packageName, periodType (MONTH/YEAR), priceValue. Üst sekmede ilk açılan fiyat
12 aylık paketin aya bölünmüş hâlidir; bu yüzden görünen yazı değil bu veri okunur.
Haftalık, 6 aylık, "Avantajlı Saatler" ve ikili paket okunmaz. İndirimli satılan (priceValue ≠ originalPrice) paket atlanır.
"""

from decimal import Decimal

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, snippet
from app.fetchers.next_data import dicts_with, next_data
from app.models.enums import Currency, Period

_PERIODS = {"MONTH": Period.MONTHLY, "YEAR": Period.YEARLY}


class GamePlusFetcher(Fetcher):
    packages: dict[str, str]  # sayfadaki paket adı → plans.name

    def parse(self, html: str, url: str) -> list[FetchResult]:
        found: dict[str, set[tuple[Decimal, Decimal]]] = {}
        for item in dicts_with(next_data(html), "packageName", "periodType", "priceValue", "originalPrice"):
            name, period = self.packages.get(item["packageName"]), _PERIODS.get(item["periodType"])
            if name is None or period is None or not item.get("isActive") or item.get("isTrialPackage"):
                continue
            spec = next((p for p in self.plans if p.name == name and p.period == period), None)
            if spec is not None:
                found.setdefault(spec.key, set()).add((Decimal(str(item["priceValue"])), Decimal(str(item["originalPrice"]))))
        if not found:
            raise ParseError("GAME+ sayfa verisinde beklenen paketler yok.")
        results = []
        for key, prices in found.items():
            spec = self.spec(key)
            if len(prices) != 1:
                raise ParseError(f"{spec.name} için birden fazla fiyat var.")
            price, original = prices.pop()
            if price != original:
                self.skip(key, "indirimli satılıyor")
                continue
            results.append(FetchResult(key, price.quantize(Decimal("0.01")), Currency.TRY, spec.period,
                                       snippet(f"GAME+ {spec.name} {spec.period.value}: {price} ₺"), url))
        return results


class GeForceNowFetcher(GamePlusFetcher):
    service_slug = "geforce-now"
    url = "https://gameplus.com.tr/gfn/paketler"
    plans = (
        PlanSpec(key="performance-monthly", name="Performance", period=Period.MONTHLY),
        PlanSpec(key="performance-yearly", name="Performance", period=Period.YEARLY),
        PlanSpec(key="ultimate-monthly", name="Ultimate", period=Period.MONTHLY),
        PlanSpec(key="ultimate-yearly", name="Ultimate", period=Period.YEARLY),
    )
    packages = {"PERFORMANCE": "Performance", "ULTIMATE": "Ultimate"}


class UbisoftPlusFetcher(GamePlusFetcher):
    service_slug = "ubisoft-plus"
    url = "https://gameplus.com.tr/ubisoft/paketler"
    plans = (
        PlanSpec(key="classics-monthly", name="Classics", period=Period.MONTHLY),
        PlanSpec(key="premium-monthly", name="Premium", period=Period.MONTHLY),
    )
    packages = {"Ubisoft+ Classics": "Classics", "Ubisoft+ Premium": "Premium"}
