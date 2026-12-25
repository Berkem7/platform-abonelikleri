"""X Premium — X'in resmi yardım sayfası (help.x.com/tr/using-x/x-premium).

Sayfadaki ülke fiyat tablosunun sütunları dönemi ve kanalı açıkça yazar, ör.
"Temel Kademe Aylık Fiyatlandırması (Web)". "Türkiye" satırındaki "56,25 TRY" gibi değerler okunur:
  Temel Kademe Aylık (Web)    → Basic aylık
  Premium Kademesi Aylık (Web) → Premium aylık
  Premium+ Kademesi Aylık (Web) → Premium+ aylık
Yıllık sütunlar için veritabanında paket yok. Tablo ve Türkiye satırı tam olarak bir kez
bulunmalı; değer "X TRY" kalıbına uymazsa o paket okunmaz.
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

COLUMNS = {
    "Temel Kademe Aylık Fiyatlandırması (Web)": ("basic", "Basic"),
    "Premium Kademesi Aylık Fiyatlandırması (Web)": ("premium", "Premium"),
    "Premium+ Kademesi Aylık Fiyatlandırması (Web)": ("premium-plus", "Premium+"),
}
_TRY = re.compile(r"^(\d{1,3}(?:\.\d{3})*,\d{2}) TRY$")


def _cells(row) -> list[str]:
    return [" ".join(c.text().replace("\xa0", " ").split()) for c in row.css("th, td")]


class XPremiumFetcher(Fetcher):
    service_slug = "x-premium"
    url = "https://help.x.com/tr/using-x/x-premium"
    plans = tuple(PlanSpec(key=key, name=name, period=Period.MONTHLY) for key, name in COLUMNS.values())

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        found = []
        for table in tree.css("table"):
            rows = [_cells(r) for r in table.css("tr")]
            turkey = [r for r in rows if r and r[0] == "Türkiye"]
            if rows and set(COLUMNS) <= set(rows[0]) and turkey:
                found.append((rows[0], turkey))
        if len(found) != 1:
            raise ParseError(f"Web fiyat tablosu (Türkiye satırlı) {len(found)} kez bulundu; tam olarak 1 bekleniyordu.")
        header, turkey = found[0]
        if len(turkey) != 1:
            raise ParseError(f"Türkiye satırı {len(turkey)} kez bulundu; tam olarak 1 bekleniyordu.")
        row = turkey[0]
        if len(row) != len(header):
            raise ParseError("Türkiye satırındaki hücre sayısı başlıkla uyuşmuyor.")

        results = []
        for column, value in zip(header, row):
            if column not in COLUMNS or not (match := _TRY.match(value)):
                continue
            key, _ = COLUMNS[column]
            results.append(FetchResult(key, parse_tr_amount(match[1]), Currency.TRY, Period.MONTHLY,
                                       snippet(f"Türkiye | {column}: {value}"), url))
        return results
