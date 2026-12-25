"""tabii — resmi "Sıkça Sorulan Sorular" sayfası (tabii.com/tr/faq).

"Aylık 99 TL ödeyerek tabii Premium'u satın alabilir..." cümlesi okunur. Cümle sayfada tek tutarla
geçmelidir. Tek ücretli paket Premium'dur (aylık, taahhütsüz).
"""

import re

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_SENTENCE = re.compile(r"Aylık (\d{1,3}(?:\.\d{3})*(?:,\d{2})?) TL ödeyerek tabii Premium")


class TabiiFetcher(Fetcher):
    service_slug = "tabii"
    url = "https://www.tabii.com/tr/faq"
    plans = (PlanSpec(key="premium", name="Premium", period=Period.MONTHLY),)

    def parse(self, html: str, url: str) -> list[FetchResult]:
        found = set(_SENTENCE.findall(html))
        if len(found) != 1:
            raise ParseError(f"Premium ücret cümlesi {len(found)} farklı tutarla bulundu; tam olarak 1 bekleniyordu.")
        return [FetchResult("premium", parse_tr_amount(found.pop()), Currency.TRY, Period.MONTHLY,
                            snippet(_SENTENCE.search(html)[0]), url)]
