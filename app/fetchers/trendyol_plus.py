"""Trendyol Plus — ty-plus.trendyol.com (resmi üyelik sayfası).

Sayfanın yazıları, sayfadaki betik dosyasında durur; o dosya da bir kez istenir. Okunan cümleler:
  "Trendyol Plus ilk ay 1 TL, sonraki aylarda 75 TL olacak şekilde tahsil edilecektir."
  "Abonelik ilk aydan sonra aylık 75 TL üzerinden otomatik olarak yenilenir."
İlk ay kampanyası (1 TL) okunmaz. İki cümledeki aylık tutar aynı değilse fiyat okunmaz.
"""

import re

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_SCRIPT = re.compile(r'<script[^>]+src="(https://cdn\.dsmcdn\.com/benefits/trendyol-plus/[\w./-]+/index-(?!legacy)[\w-]+\.js)"')
_TERMS = re.compile(r'"CampaignTerms\.PlusFirstMonth\.Item[12]":"[^"]*"')
_AMOUNT = r"(\d{1,3}(?:\.\d{3})*(?:,\d{2})?) TL"
_RULES = (
    re.compile(rf"ilk ay {_AMOUNT}, sonraki aylarda (?P<monthly>{_AMOUNT}) olacak"),
    re.compile(rf"ilk aydan sonra aylık (?P<monthly>{_AMOUNT}) üzerinden otomatik olarak yenilenir"),
)


class TrendyolPlusFetcher(Fetcher):
    service_slug = "trendyol-plus"
    url = "https://ty-plus.trendyol.com/"
    plans = (PlanSpec(key="monthly", name="Aylık", period=Period.MONTHLY),)

    def linked_url(self, html: str) -> str:
        found = set(_SCRIPT.findall(html))
        if len(found) != 1:
            raise ParseError(f"Trendyol Plus sayfasında yazı dosyası {len(found)} kez bulundu; tam olarak 1 bekleniyordu.")
        return found.pop()

    def trim_linked(self, text: str) -> str:
        """3 MB'lık dosyadan sadece üyelik koşulu cümleleri (kanıt olarak da bu saklanır)."""
        return "\n".join(dict.fromkeys(_TERMS.findall(text)))

    def parse(self, html: str, url: str) -> list[FetchResult]:
        amounts = []
        for rule in _RULES:
            found = {m["monthly"] for m in rule.finditer(html)}
            if len(found) != 1:
                raise ParseError("Trendyol Plus üyelik koşullarındaki aylık ücret cümlesi bulunamadı veya çelişkili.")
            amounts.append(parse_tr_amount(found.pop()))
        if amounts[0] != amounts[1]:
            raise ParseError("Trendyol Plus koşullarındaki iki aylık ücret birbirini tutmuyor.")
        return [FetchResult("monthly", amounts[0], Currency.TRY, Period.MONTHLY,
                            snippet(f"Üyelik koşulları: ilk aydan sonra aylık {amounts[0]} TL"), url)]

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        return self.parse(pages[-1][1], self.url)
