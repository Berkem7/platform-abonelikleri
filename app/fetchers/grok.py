"""Grok (The X Subscription) — grok.com/plans, TL fiyatları.

Sayfa fiyatı JavaScript ile getirir, bu yüzden tarayıcıda açılır (browser.py). robots.txt /plans sayfasına ve sayfanın
kullandığı adreslere izin veriyor (24 Aralık 2026). Fiyatlar vergi hariçtir, sayfada notu var.

Her paket kartında görünen aylık fiyatın yanında gizli bloklar durur: paketin kendi yıllık fiyatı ve genişlik ayarı için
en pahalı paketinki. Kendi yıllık fiyatı, aylığın 8–12 katı olan tek tutardır; birden çok tutar uyuyorsa okunmaz.
"1 hafta için ₺59,99, sonra ayda ₺1.749,99" gibi tanıtım tekliflerinde kalıcı fiyat ("sonra ayda") okunur.
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

NAMES = ("Plus", "Premium", "Super", "Ultra")
YEARLY_RATIO = (8, 12)
_PRICE = r"₺\d{1,3}(?:\.\d{3})*(?:,\d{2})?"
_MONTHLY = re.compile(rf"({_PRICE}) ?/ay")
_TRIAL = re.compile(rf"({_PRICE}) \d+ (?:gün|hafta|ay) için \1, sonra ayda ({_PRICE})")
_YEARLY = re.compile(rf"({_PRICE})/yıl")


def _text(node, hidden: bool = True) -> str:
    """Parçaların arasına boşluk koyarak düz yazı. hidden=False: ekranda görünmeyen parçalar atılır."""
    if not hidden:
        node = LexborHTMLParser(node.html).body
        for part in node.css('[aria-hidden="true"]'):
            part.decompose()
    return " ".join(node.text(separator=" ").replace("\xa0", " ").split())


class GrokFetcher(Fetcher):
    service_slug = "grok"
    url = "https://grok.com/plans"
    rendered = {url: re.compile(r"₺[\d.]+,\d{2}/yıl")}
    plans = tuple(
        PlanSpec(key=f"{name}-{period.value}", name=name, period=period)
        for name in NAMES for period in (Period.MONTHLY, Period.YEARLY)
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        cards = {}
        for head in LexborHTMLParser(html).css(".x-commerce-plan-head"):
            title, grid = head.child, head.css_first("div.grid")
            name = _text(title).split(" ")[0] if title is not None else ""
            if grid is None or name in cards:
                raise ParseError("Grok paket kartları beklenen yapıda değil.")
            cards[name] = grid
        if set(cards) != set(NAMES):
            raise ParseError(f"Grok paketleri beklenenden farklı: {', '.join(sorted(cards)) or 'hiç paket yok'}.")
        results = []
        for name, grid in cards.items():
            visible = [b for b in grid.iter() if b.attributes.get("aria-hidden") != "true"]
            shown = _text(visible[0], hidden=False) if len(visible) == 1 else ""
            match = _TRIAL.search(shown) or _MONTHLY.fullmatch(shown)
            if not match:  # kalıba uymayan kart okunmaz, kontrol başarısız olur
                continue
            monthly = parse_tr_amount(match[match.lastindex])
            low, high = (monthly * r for r in YEARLY_RATIO)
            yearly = {a: t for t in _YEARLY.findall(_text(grid)) if low <= (a := parse_tr_amount(t)) <= high}
            results.append(FetchResult(f"{name}-monthly", monthly, Currency.TRY, Period.MONTHLY, snippet(f"{name}: {shown}"), url))
            if len(yearly) == 1:
                [(amount, text)] = yearly.items()
                results.append(FetchResult(f"{name}-yearly", amount, Currency.TRY, Period.YEARLY, snippet(f"{name}: {text}/yıl"), url))
        return results
