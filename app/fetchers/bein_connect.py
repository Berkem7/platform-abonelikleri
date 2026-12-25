"""beIN CONNECT — resmi Digiturk "Kutusuz TV Paketleri" sayfası.

Digiturk'ün paket sayfası "beIN CONNECT Digiturk'lülere Ücretsiz!" der; uydu kutusu gerektirmeyen iki paket
okunur. Fiyatlar kredi kartıyla, 12 ay kullanım sözüyle aylıktır. beinconnect.com.tr programı reddettiği
için okunmaz.

Kart sayfada birkaç kez tekrarlanır: data-price ile görünen "12 Taksitle Ayda 499 TL" aynı olmalı ve bütün
tekrarlar aynı tutarı vermelidir.
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_MONTHLY = re.compile(r"\b12 Taksitle Ayda (\d{1,3}(?:\.\d{3})*(?:,\d{2})?) TL$")
_ROUTES = {
    "taraftar": "taraftar-paketi-kredi-kartli",
    "yildiz-dolu": "yildiz-dolu-paketi-kutusuz-kredi-kartli-kredi-kartli",
}


class BeinConnectFetcher(Fetcher):
    service_slug = "bein-connect"
    url = "https://www.digiturk.com.tr/kutusuz-tv-paketleri"
    plans = (
        PlanSpec(key="taraftar", name="Taraftar (12 ay taahhütlü)", period=Period.MONTHLY),
        PlanSpec(key="yildiz-dolu", name="Yıldız Dolu (12 ay taahhütlü)", period=Period.MONTHLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        cards = LexborHTMLParser(html).css(".package-card")
        if not cards:
            raise ParseError("Kutusuz TV paket kartları bulunamadı.")
        results = []
        for spec in self.plans:
            found = {}
            for card in cards:
                attrs = card.attributes
                if attrs.get("data-routechild") != _ROUTES[spec.key] or attrs.get("data-invoicetype") != "credit-card":
                    continue
                area = card.css_first(".card-moneyArea")
                text = " ".join(area.text(separator=" ").replace("\xa0", " ").split()) if area else ""
                shown = _MONTHLY.search(text)
                if shown is None or f"{parse_tr_amount(shown[1]):.2f}" != attrs.get("data-price"):
                    raise ParseError(f"{spec.name}: karttaki aylık fiyat ile sayfa verisi aynı değil.")
                found[parse_tr_amount(shown[1])] = f"{attrs.get('data-name')} {text}"
            if len(found) == 1:  # yoksa veya çelişkiliyse bu paket okunmaz
                amount, text = found.popitem()
                results.append(FetchResult(spec.key, amount, Currency.TRY, spec.period, snippet(text), url))
        return results
