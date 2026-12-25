"""Deezer — resmi Türkiye üyelik sayfası (deezer.com/tr/offers).

Sayfa sunucuda üretilir. "Aylık" sekmesi (tab-monthly) seçili olmalı; o paneldeki her kart
<h2> içinde paket adı ve "1 ay ücretsiz / sonrasında ayda 59,99 TL" yazar. Ücretsiz deneme
sonrası yazan tutar kalıcı aylık ücrettir.
Sitede → veritabanında: Premium → Bireysel, Duo → Duo, Family → Aile.

Okunmayanlar: kartta indirim/yüzde gibi kampanya ifadesi, "ayda X TL" kalıbına uymayan veya
birden fazla tutar içeren fiyat, aynı adla birden fazla kart. Öğrenci paketi bu sayfada yok
(elle kontrol). Yıllık fiyatlar için veritabanında paket yok.
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

CARD_TO_PLAN = {"Premium": ("bireysel", "Bireysel"), "Duo": ("duo", "Duo"), "Family": ("aile", "Aile")}
_AMOUNT = r"\d{1,3}(?:\.\d{3})*,\d{2}"
_PRICE = re.compile(rf"\bsonrasında ayda ({_AMOUNT}) TL$")
_CAMPAIGN = re.compile(r"indirim|%|kampanya|ilk \d+ ay", re.I)


def _text(node) -> str:
    return " ".join(node.text().replace("\xa0", " ").split())


class DeezerFetcher(Fetcher):
    service_slug = "deezer"
    url = "https://www.deezer.com/tr/offers"
    plans = tuple(PlanSpec(key=key, name=name, period=Period.MONTHLY) for key, name in CARD_TO_PLAN.values())

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        tab = tree.css_first("#toggle-tab-monthly")
        if tab is None or tab.attributes.get("aria-selected") != "true":
            raise ParseError('"Aylık" sekmesi seçili değil; fiyatların dönemi belli değil.')
        panels = tree.css('ul[role="tabpanel"][aria-labelledby="tab-monthly"]')
        if len(panels) != 1:
            raise ParseError(f"Aylık paket paneli {len(panels)} kez bulundu; tam olarak 1 bekleniyordu.")

        cards: dict[str, list] = {}
        for item in (n for n in panels[0].iter() if n.tag == "li"):  # sadece doğrudan alt kartlar
            title = item.css_first("h2")
            if title is not None:
                cards.setdefault(_text(title), []).append(item)

        results = []
        for title, (key, name) in CARD_TO_PLAN.items():
            found = cards.get(title, [])
            if len(found) > 1:
                self.skip(key, f'"{title}" birden fazla kartta; hangisi doğru bilinmez.')
            if len(found) != 1:
                continue
            price_links = [t for a in found[0].css("a") if "TL" in (t := _text(a))]
            card_text = _text(found[0])
            if _CAMPAIGN.search(card_text):
                self.skip(key, "Kartta kampanya/indirim var; kalıcı fiyat okunmadı.")
                continue
            if len(price_links) != 1 or len(re.findall(_AMOUNT, price_links[0])) != 1:
                continue
            match = _PRICE.search(price_links[0])
            if not match:
                continue
            results.append(
                FetchResult(
                    plan_key=key,
                    amount=parse_tr_amount(match[1]),
                    currency=Currency.TRY,
                    period=Period.MONTHLY,
                    raw_snippet=snippet(f"Aylık | {title}: {price_links[0]}"),
                    page_url=url,
                )
            )
        if not results and not getattr(self, "skip_reasons", None):
            raise ParseError("Aylık panelde okunabilir paket kartı yok.")
        return results
