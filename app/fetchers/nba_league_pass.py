"""NBA League Pass — nba.com/league-pass-purchase (Türkiye'den açılınca TL fiyat gösterir).

Sayfa verisinde her paket periodCode ("MON" aylık, "YER" sezonluk) ve {"currency": "TRY", "price": ...} taşır.
Sezonluk fiyatlarda "ÖN ÖDEME İNDİRİMİ" yazar ve fiyat sezon ilerledikçe düşer; bu yüzden sadece aylık paketler okunur.
"""

from decimal import Decimal

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, snippet
from app.fetchers.next_data import dicts_with, next_data
from app.models.enums import Currency, Period

_SKUS = {"BLPPMONTHLY": ("standard-monthly", "League Pass"), "BLPEMONTHLY": ("premium-monthly", "League Pass Premium")}


class NBALeaguePassFetcher(Fetcher):
    service_slug = "nba-league-pass"
    url = "https://www.nba.com/league-pass-purchase"
    plans = (
        PlanSpec(key="standard-monthly", name="League Pass", period=Period.MONTHLY),
        PlanSpec(key="premium-monthly", name="League Pass Premium", period=Period.MONTHLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        found: dict[str, set[Decimal]] = {}
        for item in dicts_with(next_data(html), "sku", "periodCode", "title", "price"):
            if item["sku"] not in _SKUS:
                continue
            key, title = _SKUS[item["sku"]]
            price = item["price"]
            if item["periodCode"] != "MON" or item["title"] != title or price.get("currency") != "TRY":
                raise ParseError(f"NBA paketi beklenen gibi değil: {item['title']!r} {item['periodCode']!r} {price.get('currency')!r}")
            if item.get("isStrikeThrough"):
                self.skip(key, "indirimli satılıyor")
                continue
            found.setdefault(key, set()).add(Decimal(str(price["price"])))
        if not found and not getattr(self, "skip_reasons", None):
            raise ParseError("NBA sayfa verisinde aylık League Pass paketi yok.")
        if any(len(prices) != 1 for prices in found.values()):
            raise ParseError("Aynı NBA paketi için birden fazla fiyat var.")
        return [FetchResult(key, amount.quantize(Decimal("0.01")), Currency.TRY, Period.MONTHLY,
                            snippet(f"{self.spec(key).name}: {amount} TRY / ay"), url)
                for key, prices in found.items() for amount in prices]
