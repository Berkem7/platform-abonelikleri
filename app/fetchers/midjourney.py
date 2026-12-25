"""Midjourney — resmi yardım merkezindeki plan karşılaştırma tablosu (docs.midjourney.com).

Midjourney ülkeye özel fiyat sayfası yayınlamaz; fiyatlar USD'dir. Tablonun başlık satırı plan
adlarıdır ("Basic Plan", "Standard Plan", "Pro Plan", "Mega Plan"), "Monthly Price" satırı aylık
ödemede fiyatlardır ("$10"). "Annual Price" satırında önce yılın toplamı, sonra parantezde aylık karşılığı
yazar ("$96 ($8 / month)"); toplam okunur ve aylık karşılığın 12 katı olduğu denetlenir.
Tablo tam olarak bir kez bulunmalı; hücre "$X" kalıbına uymazsa o plan okunmaz.
"""

import re
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, snippet
from app.models.enums import Currency, Period

COLUMNS = {"Basic Plan": ("basic", "Basic"), "Standard Plan": ("standard", "Standard"), "Pro Plan": ("pro", "Pro"),
           "Mega Plan": ("mega", "Mega")}
_USD = re.compile(r"^\$(\d{1,3}(?:,\d{3})*)$")
_USD_YEAR = re.compile(r"^\$(\d{1,3}(?:,\d{3})*) ?\(\$(\d+) / month\)$")


def _cells(row) -> list[str]:
    return [" ".join(c.text().replace("\xa0", " ").split()) for c in row.css("th, td")]


class MidjourneyFetcher(Fetcher):
    service_slug = "midjourney"
    url = "https://docs.midjourney.com/hc/en-us/articles/27870484040333-Comparing-Midjourney-Plans"
    plans = tuple(
        PlanSpec(key=key + suffix, name=name, period=period, currency=Currency.USD)
        for suffix, period in (("", Period.MONTHLY), ("-yearly", Period.YEARLY)) for key, name in COLUMNS.values()
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        tables = []
        for table in tree.css("table"):
            rows = [_cells(r) for r in table.css("tr")]
            monthly = [r for r in rows if r and r[0] == "Monthly Price"]
            annual = [r for r in rows if r and r[0] == "Annual Price"]
            if rows and "Basic Plan" in rows[0] and len(monthly) == 1:
                tables.append((rows[0], monthly[0], annual[0] if len(annual) == 1 else []))
        if len(tables) != 1:
            raise ParseError(f'"Monthly Price" satırlı plan tablosu {len(tables)} kez bulundu; tam olarak 1 bekleniyordu.')
        header, monthly, annual = tables[0]
        if len(header) != len(monthly):
            raise ParseError("Aylık fiyat satırındaki hücre sayısı başlıkla uyuşmuyor.")

        results = []
        for column, value in zip(header, monthly):
            if column not in COLUMNS or not (match := _USD.match(value)):
                continue
            key, _ = COLUMNS[column]
            results.append(FetchResult(key, Decimal(match[1].replace(",", "")).quantize(Decimal("0.01")), Currency.USD,
                                       Period.MONTHLY, snippet(f"Monthly Price | {column}: {value}"), url))
        # Yıllık satır yoksa veya kalıba uymazsa o paketler "bulunamadı" olur; aylık fiyatlar yine okunur
        for column, value in zip(header, annual if len(annual) == len(header) else []):
            if column not in COLUMNS or not (match := _USD_YEAR.match(value)):
                continue
            total = Decimal(match[1].replace(",", ""))
            if total != Decimal(match[2]) * 12:
                continue
            key, _ = COLUMNS[column]
            results.append(FetchResult(f"{key}-yearly", total.quantize(Decimal("0.01")), Currency.USD,
                                       Period.YEARLY, snippet(f"Annual Price | {column}: {value}"), url))
        return results
