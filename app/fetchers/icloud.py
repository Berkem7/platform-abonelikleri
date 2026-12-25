"""iCloud+ — Apple'ın resmi destek sayfası (support.apple.com/tr-tr/108047).

Sayfada ülke ülke aylık fiyat tabloları var. Sütun başlıkları depolama boyutları
("50 GB" … "12 TB"), "Türkiye (TRY)" satırı TL fiyatlarıdır ("1699,99 TL").
Türkiye satırı tam olarak bir kez bulunmalı; yoksa veya birden fazlaysa okunmaz.
"""

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

SIZES = ("50 GB", "200 GB", "2 TB", "6 TB", "12 TB")


class ICloudFetcher(Fetcher):
    service_slug = "icloud-plus"
    url = "https://support.apple.com/tr-tr/108047"
    plans = tuple(PlanSpec(key=size.replace(" ", "").lower(), name=size, period=Period.MONTHLY) for size in SIZES)

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        found = []
        for table in tree.css("table"):
            rows = table.css("tr")
            if not rows:
                continue
            header = [" ".join(c.text().split()) for c in rows[0].css("th, td")]
            for row in rows[1:]:
                cells = [" ".join(c.text().split()) for c in row.css("th, td")]
                if cells and cells[0].startswith("Türkiye") and "(TRY)" in cells[0]:
                    found.append((header, cells))
        if len(found) != 1:
            raise ParseError(f"Türkiye (TRY) satırı {len(found)} kez bulundu; tam olarak 1 bekleniyordu.")

        header, cells = found[0]
        if len(header) != len(cells):
            raise ParseError("Türkiye satırındaki hücre sayısı başlıkla uyuşmuyor.")
        results = []
        for column, value in zip(header[1:], cells[1:]):
            if column not in SIZES:
                continue
            if "TL" not in value:
                raise ParseError(f"{column} fiyatında TL yok: {value!r}")
            results.append(
                FetchResult(
                    plan_key=column.replace(" ", "").lower(),
                    amount=parse_tr_amount(value),
                    currency=Currency.TRY,
                    period=Period.MONTHLY,
                    raw_snippet=snippet(f"{cells[0]} | {column}: {value}"),
                    page_url=url,
                )
            )
        return results
