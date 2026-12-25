"""Spotify — resmi Türkiye Premium sayfası (spotify.com/tr-tr/premium/).

Sayfada JSON-LD fiyat yok. Her plan kartında h3 başlığı (Bireysel, Öğrenci, Duo, Aile) ve
altında fiyat satırları var. Kalıcı fiyat iki biçimde yazılır:
  - "₺159 / ay"
  - "İlk 3 ay boyunca ücretsiz" + "Sonra ayda ₺115"   (kampanya + kalıcı fiyat)
Kampanya satırları ("İlk ... ücretsiz", "3 ay boyunca ₺59") okunmaz; sadece kalıcı fiyat alınır.
Bir kartta birden fazla farklı kalıcı fiyat varsa o kart okunmaz.
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

PLAN_NAMES = ("Bireysel", "Öğrenci", "Duo", "Aile")
_REGULAR_PRICE = (
    re.compile(r"^₺\s*([\d.,]+)\s*/\s*ay$"),  # "₺159 / ay"
    re.compile(r"^Sonra ayda ₺\s*([\d.,]+)$"),  # "Sonra ayda ₺115"
)


def _key(name: str) -> str:
    return {"Bireysel": "bireysel", "Öğrenci": "ogrenci", "Duo": "duo", "Aile": "aile"}[name]


class SpotifyFetcher(Fetcher):
    service_slug = "spotify"
    # /tr/premium/ adresi buraya yönlendiriyor; doğrudan Türkiye adresi kullanılır
    url = "https://www.spotify.com/tr-tr/premium/"
    plans = tuple(PlanSpec(key=_key(name), name=name, period=Period.MONTHLY) for name in PLAN_NAMES)

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        results = []
        cards = 0
        for heading in tree.css("h3"):
            name = " ".join(heading.text().split())
            if name not in PLAN_NAMES or heading.parent is None:
                continue
            cards += 1
            lines = [" ".join(p.text().split()) for p in heading.parent.css("p")]
            amounts = {
                match.group(1)
                for line in lines
                for pattern in _REGULAR_PRICE
                if (match := pattern.match(line))
            }
            if len(amounts) != 1:
                continue  # kalıcı fiyat yok veya belirsiz: tahmin edilmez (paket "bulunamadı" olur)
            results.append(
                FetchResult(
                    plan_key=_key(name),
                    amount=parse_tr_amount(amounts.pop()),
                    currency=Currency.TRY,
                    period=Period.MONTHLY,
                    raw_snippet=snippet(f"{name}: {' | '.join(lines)}"),
                    page_url=url,
                )
            )
        if cards == 0:
            raise ParseError("Plan kartları (Bireysel, Öğrenci, Duo, Aile) bulunamadı: sayfa yapısı değişmiş olabilir.")
        return results
