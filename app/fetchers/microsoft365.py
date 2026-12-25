"""Microsoft 365 — resmi Türkiye "tüm ürünleri karşılaştır" sayfası.

Sayfada JSON-LD fiyat yok (sadece kurum ve SSS bilgisi); fiyatlar her ürün kartındaki
`.price-heading` öğesinde "₺329,99/ay" / "₺3.299,99/yıl" biçiminde durur. Kartın başlığı
(h2) paketi, metindeki "/ay" veya "/yıl" dönemi belirler.

Kampanya: kartta üstü çizili eski fiyat (`.msa-original-price`) doluysa gösterilen fiyat
indirimlidir; o kart okunmaz (paket "bulunamadı" sayılır, admin bakar).

"Microsoft 365 Temel" bu sayfada yer almaz; ek sayfadan (microsoft.com/tr-tr/microsoft-365/basic) okunur.
Oradaki plan kartında yıllık fiyat başlıkta ("₺779,99" + "/yıl"), aylık fiyat altındaki
"Dilerseniz şu fiyattan satın alın ₺76,99/ay" bağlantısındadır.
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_PRICE = re.compile(r"^₺\s*([\d.,]+)\s*/\s*(ay|yıl)$")
_BASIC_TITLE = "Microsoft 365 Temel"
_BASIC_AMOUNT = re.compile(r"^₺\s*([\d.,]+)$")
_BASIC_MONTHLY = re.compile(r"₺\s*([\d.,]+)\s*/\s*ay$")
_CARD_TITLES = {
    "Microsoft 365 Bireysel": "Bireysel",
    "Microsoft 365 Aile": "Aile",
    "Microsoft 365 Premium": "Premium",
}


class Microsoft365Fetcher(Fetcher):
    service_slug = "microsoft-365"
    url = "https://www.microsoft.com/tr-tr/microsoft-365/buy/compare-all-microsoft-365-products"
    extra_urls = ("https://www.microsoft.com/tr-tr/microsoft-365/basic",)
    optional_pages = {extra_urls[0]: ("temel-monthly", "temel-yearly")}
    plans = tuple(
        PlanSpec(key=f"{name.lower()}-{period.value}", name=name, period=period)
        for name in ("Temel", "Bireysel", "Aile", "Premium")
        for period in (Period.MONTHLY, Period.YEARLY)
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        headings = tree.css(".price-heading")
        if not headings:
            raise ParseError("Fiyat öğesi (.price-heading) bulunamadı: sayfa yapısı değişmiş olabilir.")

        results = []
        for heading in headings:
            title = _card_title(heading)
            plan_name = _CARD_TITLES.get(title or "")
            if plan_name is None:
                continue  # bizim takip etmediğimiz bir ürün kartı
            original = heading.parent.css_first(".msa-original-price") if heading.parent else None
            if original is not None and original.text().strip():
                continue  # indirimli (kampanya) fiyat okunmaz
            text = " ".join(heading.text().split())
            match = _PRICE.match(text)
            if not match:
                raise ParseError(f"{title} fiyatı beklenen biçimde değil: {text!r}")
            period = Period.MONTHLY if match.group(2) == "ay" else Period.YEARLY
            results.append(
                FetchResult(
                    plan_key=f"{plan_name.lower()}-{period.value}",
                    amount=parse_tr_amount(match.group(1)),
                    currency=Currency.TRY,
                    period=period,
                    raw_snippet=snippet(f"{title}: {text}"),
                    page_url=url,
                )
            )
        return results

    def parse_basic(self, html: str, url: str) -> list[FetchResult]:
        cards = [c for c in LexborHTMLParser(html).css("div.sku[data-ocr-product]")
                 if _text(c.css_first(".sku__title")) == _BASIC_TITLE]
        if not cards:
            raise ParseError(f"{_BASIC_TITLE} kartı bulunamadı.")
        results = []
        for card in cards:
            yearly = _BASIC_AMOUNT.match(_text(card.css_first(".sku__pricing-current")))
            if yearly is None or _text(card.css_first(".sku__detail-recurrence")) != "/yıl":
                raise ParseError(f"{_BASIC_TITLE} yıllık fiyatı beklenen biçimde değil.")
            results.append(self._basic(yearly, Period.YEARLY, url))
            for link in card.css(".sku__footnote a"):
                if monthly := _BASIC_MONTHLY.search(_text(link)):
                    results.append(self._basic(monthly, Period.MONTHLY, url))
        return results

    @staticmethod
    def _basic(match: re.Match, period: Period, url: str) -> FetchResult:
        text = f"{_BASIC_TITLE}: ₺{match[1]}/{'ay' if period == Period.MONTHLY else 'yıl'}"
        return FetchResult(f"temel-{period.value}", parse_tr_amount(match[1]), Currency.TRY, period, snippet(text), url)

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (url, html), basic = pages
        return self.parse(html, url) + self.parse_optional(self.parse_basic, basic)


def _text(node) -> str:
    return " ".join(node.text().replace("\xa0", " ").split()) if node is not None else ""


def _card_title(node) -> str | None:
    """Fiyat öğesinin bulunduğu kartın başlığı (en yakın atadaki ilk h2)."""
    for _ in range(12):
        node = node.parent
        if node is None:
            return None
        title = node.css_first("h2")
        if title is not None:
            return " ".join(title.text().split())
    return None
