"""Apple Arcade — Apple'ın resmi Türkiye sayfası (apple.com/tr/apple-arcade/).

Fiyat, sayfanın yapılandırılmış SSS verisinde (application/ld+json, FAQPage) "Abonelik ücreti
ne kadar?" sorusunun cevabında tek cümle olarak yazar: "Apple Arcade aboneliği ayda 69,99 TL."
Bu veri içinde kaçışsız HTML olduğu için JSON olarak ayrıştırılamaz; bu yüzden sadece bu cümle
aranır. Cümle FAQPage bloğunda tam olarak bir kez geçmeli; yoksa veya birden fazlaysa okunmaz.
Kampanya cümleleri ("3 ay boyunca ücretsiz") bu kalıba uymaz, alınmaz.
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_SENTENCE = re.compile(r"Apple Arcade aboneliği ayda (\d{1,3}(?:\.\d{3})*,\d{2})\s*TL\.")


class AppleArcadeFetcher(Fetcher):
    service_slug = "apple-arcade"
    url = "https://www.apple.com/tr/apple-arcade/"
    plans = (PlanSpec(key="bireysel", name="Bireysel", period=Period.MONTHLY),)

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        faq = [s.text() for s in tree.css('script[type="application/ld+json"]') if '"FAQPage"' in s.text()]
        if len(faq) != 1:
            raise ParseError(f"Yapılandırılmış SSS verisi (FAQPage) {len(faq)} kez bulundu; tam olarak 1 bekleniyordu.")
        text = " ".join(faq[0].replace("\xa0", " ").split())
        if "Abonelik ücreti ne kadar?" not in text:
            raise ParseError('"Abonelik ücreti ne kadar?" sorusu SSS verisinde yok.')
        matches = _SENTENCE.findall(text)
        if len(matches) != 1:
            raise ParseError(f"Aylık ücret cümlesi {len(matches)} kez bulundu; tam olarak 1 bekleniyordu.")
        return [
            FetchResult(
                plan_key="bireysel",
                amount=parse_tr_amount(matches[0]),
                currency=Currency.TRY,
                period=Period.MONTHLY,
                raw_snippet=snippet(f"SSS: Apple Arcade aboneliği ayda {matches[0]} TL."),
                page_url=url,
            )
        ]
