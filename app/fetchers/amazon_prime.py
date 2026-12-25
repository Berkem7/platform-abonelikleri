"""Amazon Prime — Amazon Türkiye'nin resmi Prime sayfası (amazon.com.tr/prime).

Sayfanın üst bölümünde tek cümle: "İlk 30 günden sonra Prime sadece 99,90₺/ay." Ücretsiz deneme
sonrası yazan tutar kalıcı aylık ücrettir. Cümle sayfada tam olarak bir kez (tek tutarla) geçmeli.
Reklamsız Prime Video eklentisinin fiyatı ikinci sayfadan okunur: Amazon müşteri hizmetleri
"Prime Üyeliği Hakkında" ("... tarihinden itibaren aylık 59,90 TL fiyatıyla sunulmaktadır").
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_SENTENCE = re.compile(r"İlk \d+ günden sonra Prime sadece (\d{1,3}(?:\.\d{3})*,\d{2})\s*₺/ay\.")

_ADDON = re.compile(r"Reklamsız Prime Video seçeneği, [^.]{0,60}?aylık (\d{1,3}(?:\.\d{3})*,\d{2}) TL fiyatıyla sunulmaktadır")


def _visible_text(html: str) -> str:
    tree = LexborHTMLParser(html)
    for node in tree.css("script, style, noscript"):
        node.decompose()
    return " ".join(tree.body.text(separator=" ").replace("\xa0", " ").split()) if tree.body else ""


class AmazonPrimeFetcher(Fetcher):
    service_slug = "amazon-prime"
    url = "https://www.amazon.com.tr/prime"
    extra_urls = ("https://www.amazon.com.tr/gp/help/customer/display.html?nodeId=TXpRw7kgU759YPpZtz",)
    optional_pages = {extra_urls[0]: ("ad-free",)}
    plans = (
        PlanSpec(key="prime", name="Prime", period=Period.MONTHLY),
        PlanSpec(key="ad-free", name="Reklamsız Prime Video eklentisi", period=Period.MONTHLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        text = _visible_text(html)
        found = _SENTENCE.findall(text)
        if len(set(found)) != 1:
            raise ParseError(f"Prime aylık ücret cümlesi {len(set(found))} farklı tutarla bulundu; tam olarak 1 bekleniyordu.")
        return [
            FetchResult(
                plan_key="prime",
                amount=parse_tr_amount(found[0]),
                currency=Currency.TRY,
                period=Period.MONTHLY,
                raw_snippet=snippet(_SENTENCE.search(text)[0]),
                page_url=url,
            )
        ]

    def parse_addon(self, html: str, url: str) -> list[FetchResult]:
        text = _visible_text(html)
        if len(set(_ADDON.findall(text))) != 1:
            return []
        match = _ADDON.search(text)
        return [FetchResult("ad-free", parse_tr_amount(match[1]), Currency.TRY, Period.MONTHLY, snippet(match[0]), url)]

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (prime_url, prime), (help_url, help_html) = pages
        return self.parse(prime, prime_url) + self.parse_optional(self.parse_addon, (help_url, help_html))
