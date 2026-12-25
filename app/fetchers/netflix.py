"""Netflix — resmi Yardım Merkezi "Planlar ve Ücretler" sayfası (help.netflix.com/tr/node/24926).

Sayfada "Ücretler (Türk Lirası)" başlığının hemen altındaki listede her paket bir satırdır:
"Temel plan: Ayda 259,99 TL". Sadece bu kalıba tam uyan satırlar okunur; "ek üye" ücreti,
kampanya veya başka para birimi gibi kalıba uymayan satırlar alınmaz. Başlık tam olarak bir
kez bulunmalı; bir paket birden fazla satırda geçerse o paket okunmaz (tahmin edilmez).
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

HEADING = "Ücretler (Türk Lirası)"
PLAN_NAMES = ("Temel", "Standart", "Premium")
_LINE = re.compile(r"^(Temel|Standart|Premium) plan\s*:\s*Ayda\s+(\d{1,3}(?:\.\d{3})*(?:,\d{2})?)\s*TL$")


class NetflixFetcher(Fetcher):
    service_slug = "netflix"
    url = "https://help.netflix.com/tr/node/24926"
    plans = tuple(PlanSpec(key=name.lower(), name=name, period=Period.MONTHLY) for name in PLAN_NAMES)

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        headings = [h for h in tree.css("h2, h3, h4") if " ".join(h.text().split()) == HEADING]
        if len(headings) != 1:
            raise ParseError(f'"{HEADING}" başlığı {len(headings)} kez bulundu; tam olarak 1 bekleniyordu.')

        price_list = headings[0].next
        while price_list is not None and price_list.tag not in ("ul", "ol"):
            if price_list.tag in ("h2", "h3", "h4"):
                price_list = None  # başlığın altında liste yok
                break
            price_list = price_list.next
        if price_list is None:
            raise ParseError(f'"{HEADING}" başlığının altında fiyat listesi yok.')

        lines: dict[str, list[str]] = {}
        for paragraph in price_list.css("p"):
            text = " ".join(paragraph.text().split())
            match = _LINE.match(text)
            if match:
                lines.setdefault(match[1], []).append(text)

        results = []
        for name, texts in lines.items():
            if len(set(texts)) != 1:
                continue  # aynı paket için farklı satırlar: hangisi doğru bilinmez, okunmaz
            amount_text = _LINE.match(texts[0])[2]
            results.append(
                FetchResult(
                    plan_key=name.lower(),
                    amount=parse_tr_amount(amount_text),
                    currency=Currency.TRY,
                    period=Period.MONTHLY,
                    raw_snippet=snippet(f"{HEADING} | {texts[0]}"),
                    page_url=url,
                )
            )
        if not results:
            raise ParseError("Fiyat listesinde okunabilir paket satırı yok.")
        return results
