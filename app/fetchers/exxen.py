"""Exxen ve Exxen Spor — resmi yardım merkezi, "Exxen'de hangi tip üyelikler var?" sayfası.

exxen.com'daki SSS bağlantısı bu yardım merkezine gider. Satış sayfası (exxen.com/tr/paketler) fiyat göstermez.

Sayfa Temel Paket için "Reklamlı: ₺275,00" ve "Reklamsız: ₺113,00" yazar; ikincisi toplam fiyat değil,
reklamsıza geçiş için ek ödemedir. Reklamsız Exxen = Reklamlı + ek ödeme. Bu toplam aynı sayfadan iki yolla
sağlanır: Reklamsız (Exxen + Spor) − Spor eki de aynı tutarı vermelidir. Tutmazsa hiçbir fiyat okunmaz.
"""

import re
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_P = r"₺(\d{1,3}(?:\.\d{3})*,\d{2})"
_PRICES = re.compile(
    rf"Exxen Aylık – Temel Paket Reklamlı: {_P} Reklamsız: {_P} "
    r"Temel Paket satın alındıktan sonra talep edilmesi halinde reklamsız pakete geçiş için ek ödeme "
    r"yapılması gerekmektedir\. Exxenspor Paket Bilgileri "
    rf"Exxenspor Aylık Toplam \(Exxen \+ Spor\): Reklamlı: {_P} Reklamsız: {_P} "
    rf"Exxenspor \(Ana pakete ek olarak satın alınırsa\): Reklamlı / Reklamsız: {_P}"
)


def _prices(html: str) -> tuple[dict[str, Decimal], str]:
    content = LexborHTMLParser(html).css(".post-content")
    if len(content) != 1:
        raise ParseError(f"Üyelik fiyatları bölümü {len(content)} kez bulundu; tam olarak 1 bekleniyordu.")
    text = " ".join(content[0].text(separator=" ").replace("\xa0", " ").split())
    found = _PRICES.findall(text)
    if len(found) != 1:
        raise ParseError("Üyelik fiyat listesi beklenen düzende değil.")
    ads, ad_free_extra, sport_ads, sport_ad_free, sport_extra = (parse_tr_amount(a) for a in found[0])
    if ads + sport_extra != sport_ads or ads + ad_free_extra != sport_ad_free - sport_extra:
        raise ParseError("Üyelik fiyatlarının toplamları birbirini tutmuyor; fiyat okunmadı.")
    return {"ads": ads, "ad-free": ads + ad_free_extra, "sport-ads": sport_ads, "sport-ad-free": sport_ad_free}, text


class ExxenFetcher(Fetcher):
    service_slug = "exxen"
    url = "https://yardim-exxen.ortusdesk.com/planlar-ve-ucretler-3/"
    plans = (
        PlanSpec(key="ads", name="Reklamlı", period=Period.MONTHLY),
        PlanSpec(key="ad-free", name="Reklamsız", period=Period.MONTHLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        prices, text = _prices(html)
        return [FetchResult(p.key, prices[p.key], Currency.TRY, p.period, snippet(text), url) for p in self.plans]


class ExxenSporFetcher(ExxenFetcher):
    """Aynı sayfa: Exxen + Spor toplam fiyatları."""

    service_slug = "exxen-spor"
    plans = (
        PlanSpec(key="sport-ads", name="Reklamlı Exxen + Spor", period=Period.MONTHLY),
        PlanSpec(key="sport-ad-free", name="Reklamsız Exxen + Spor", period=Period.MONTHLY),
    )
