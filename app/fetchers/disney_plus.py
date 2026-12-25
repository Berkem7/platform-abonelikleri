"""Disney+ — App Store Türkiye ve resmi yardım sayfası.

App Store dönem yazmaz. "Disney+ Premium" (reklamsız paket) iki fiyatla geçer: aylık ve ~10 katı yıllık. Reklamlı paket
orada yok. disneyplus.com robots.txt ile programlara kapalıdır, oraya istek atılmaz; web fiyatları programlara açık olan
resmi yardım sitesindeki "Disney+ üyelikleri ve fiyatları" yazısından okunur (JavaScript ile yüklenir, tarayıcıda açılır).
Yazı fiyatların başlangıç gününü de verir: gün gelmediyse yeni fiyat okunmaz, zam başlamış gibi gösterilmez.
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.fetchers.page_text import page_text
from app.models.enums import Channel, Currency, Period
from app.timeutil import parse_tr_date, today_istanbul

HELP_URL = "https://help.disneyplus.com/tr/article/disneyplus-tr-tr-price"
_AMOUNT = r"(\d{1,3}(?:\.\d{3})*,\d{2}) TL"
_PRICES = re.compile(rf"Aylık: {_AMOUNT} Üyeliği seç Yıllık: {_AMOUNT} Üyeliği seç")
_START = re.compile(r"Aşağıdaki fiyatlar (\d{1,2} \w+ \d{4}) itibarıyla")
WEB = {"Disney+ Reklamlı": "reklamli-web", "Disney+ Reklamsız": "reklamsiz-web"}


def _text(node) -> str:
    return " ".join(node.text(separator=" ").replace("\xa0", " ").split())


class DisneyPlusFetcher(AppStoreFetcher):
    service_slug = "disney-plus"
    url = "https://apps.apple.com/tr/app/disney/id1446075923"
    extra_urls = (HELP_URL,)
    optional_pages = {HELP_URL: tuple(f"{key}-{p}" for key in WEB.values() for p in ("monthly", "yearly"))}
    rendered = {HELP_URL: re.compile(r"\d,\d{2}\sTL")}
    plans = (
        PlanSpec(key="reklamsiz-monthly", name="Reklamsız", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="reklamsiz-yearly", name="Reklamsız", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="reklamli-web-monthly", name="Reklamlı", period=Period.MONTHLY),
        PlanSpec(key="reklamli-web-yearly", name="Reklamlı", period=Period.YEARLY),
        PlanSpec(key="reklamsiz-web-monthly", name="Reklamsız", period=Period.MONTHLY),
        PlanSpec(key="reklamsiz-web-yearly", name="Reklamsız", period=Period.YEARLY),
    )
    products = {
        "reklamsiz-monthly": Product("Disney+ Premium", "monthly"),
        "reklamsiz-yearly": Product("Disney+ Premium", "yearly"),
    }

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (url, html), web = pages
        return self.parse(html, url) + self.parse_optional(self._read_web, web)

    def _read_web(self, html: str, url: str) -> list[FetchResult]:
        start = _START.search(page_text(html))
        try:
            starts_on = parse_tr_date(start[1])
        except (TypeError, ValueError):  # cümle yok veya tarih değil
            raise ParseError("Disney+ yardım yazısında fiyatların başlangıç günü bulunamadı.") from None
        if starts_on > today_istanbul():
            for key in self.optional_pages[HELP_URL]:
                self.skip(key, f"Yardım yazısındaki yeni fiyatlar {start[1]} günü başlayacak; o gün okunacak.")
            return []
        results = []
        for row in LexborHTMLParser(html).css("table tr"):
            cells = [_text(cell) for cell in row.css("td, th")]
            if cells and cells[0] in WEB and (prices := _PRICES.fullmatch(cells[-1])):
                key, source = WEB[cells[0]], snippet(f"{cells[0]}: {cells[-1]}")
                results += [
                    FetchResult(f"{key}-monthly", parse_tr_amount(prices[1]), Currency.TRY, Period.MONTHLY, source, url),
                    FetchResult(f"{key}-yearly", parse_tr_amount(prices[2]), Currency.TRY, Period.YEARLY, source, url),
                ]
        if not results:
            raise ParseError("Disney+ yardım yazısında fiyat tablosu bulunamadı.")
        return results
