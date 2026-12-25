"""Hepsiburada Premium — resmi sayfanın arşiv kopyası.

hepsiburada.com programları engelliyor (403). Engel aşılmaz, siteye istek atılmaz; hepsiburada.com/premium
sayfasının Internet Archive'daki en yeni kopyası okunur. Fiyatlar sayfa verisindeki (__NEXT_DATA__) packageList'te durur.
"oldPrice" paketin normal fiyatıdır; "newPrice" ilk ay 1 TL gibi süreli tekliftir ve okunmaz.
"""

import json
import re

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
PACKAGES = {"AYLIK PREMIUM": ("monthly", False), "YILLIK PREMIUM": ("yearly", True)}


class HepsiburadaPremiumFetcher(Fetcher):
    service_slug = "hepsiburada-premium"
    url = "https://www.hepsiburada.com/premium"
    archived_pages = {url: ("monthly", "yearly")}
    plans = (
        PlanSpec(key="monthly", name="Aylık", period=Period.MONTHLY),
        PlanSpec(key="yearly", name="Yıllık", period=Period.YEARLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        data = _DATA.search(html)
        try:
            packages = json.loads(data[1])["props"]["pageProps"]["packageList"] if data else None
            rows = [(PACKAGES[p["displayName"]], p) for p in packages or () if p["displayName"] in PACKAGES]
            results = [self._read(*row, url) for row in rows]
        except (KeyError, TypeError, ValueError) as exc:
            raise ParseError("Hepsiburada Premium sayfasında paket listesi beklenen yapıda değil.") from exc
        if not results:
            raise ParseError("Hepsiburada Premium sayfasında paket listesi bulunamadı.")
        return results

    def _read(self, package: tuple[str, bool], row: dict, url: str) -> FetchResult:
        key, annual = package
        if row["isAnnual"] is not annual:
            raise ParseError("Hepsiburada Premium paketinin dönemi adıyla uyuşmuyor.")
        text = row["oldPriceText"]
        if not annual and row["monthlyBasePriceText"] != text:
            raise ParseError("Hepsiburada Premium aylık normal fiyatı sayfada iki farklı tutarla yazıyor.")
        amount = parse_tr_amount(text)
        shown = f"{row['displayName']}: {text}"
        return FetchResult(key, amount, Currency.TRY, self.spec(key).period, snippet(shown), url)
