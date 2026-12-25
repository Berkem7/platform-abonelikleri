"""Snapchat+ — App Store Türkiye (apps.apple.com/tr/app/snapchat/id447188370).

Snapchat'in web sayfasında fiyat yazmaz. App Store'daki uygulama içi satın almalarda aylık paket iki
adla geçer: "Snapchat+ (Monthly Plan)" ve "Snapchat+ Monthly Plan". İkisi birlikte tek bir fiyat
vermeli; farklı fiyatlar görülürse hangisi doğru bilinmez ve okunmaz.
Aile paketi tek adla geçer: "Snapchat+ Monthly Family Plan". Hediye paketleri ve Lens+ okunmaz.
"""

import re

from app.fetchers.app_store import NOT_LISTED, in_app_purchases
from app.fetchers.base import Fetcher, FetchResult, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Channel, Currency, Period

PRODUCTS = {
    "monthly": ("Snapchat+ (Monthly Plan)", "Snapchat+ Monthly Plan"),
    "family": ("Snapchat+ Monthly Family Plan",),
}
_TRY = re.compile(r"^₺(\d{1,3}(?:\.\d{3})*,\d{2})$")


class SnapchatPlusFetcher(Fetcher):
    service_slug = "snapchat-plus"
    url = "https://apps.apple.com/tr/app/snapchat/id447188370"
    plans = (
        PlanSpec(key="monthly", name="Aylık", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="family", name="Aile", period=Period.MONTHLY, channel=Channel.APP_STORE),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        purchases = in_app_purchases(html, url)
        results = []
        for key, names in PRODUCTS.items():
            prices = set().union(*(purchases.get(name, set()) for name in names))
            if len(prices) != 1 or not (match := _TRY.match(next(iter(prices)))):
                self.skip(key, f'"{names[-1]}" tek ve TL fiyatla bulunamadı.' if prices else NOT_LISTED)
                continue
            results.append(FetchResult(key, parse_tr_amount(match[1]), Currency.TRY, Period.MONTHLY,
                                       snippet(f"App Store uygulama içi: {names[-1]} {match[0]}"), url))
        return results
