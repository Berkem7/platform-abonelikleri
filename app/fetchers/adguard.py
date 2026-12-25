"""AdGuard — App Store Türkiye, uygulama içi satın almalar.

Reklam engelleyici. "AdGuard: Personal/Family" güncel paketlerdir; eski ve deneme ürünleri okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class AdGuardFetcher(AppStoreFetcher):
    service_slug = "adguard"
    url = "https://apps.apple.com/tr/app/adguard-ad-blocker-for-safari/id1047223162"
    plans = (
        PlanSpec(key="personal-monthly", name="Kişisel", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="personal-yearly", name="Kişisel", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="family-monthly", name="Aile", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="family-yearly", name="Aile", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "personal-monthly": Product("AdGuard: Personal Monthly"),
        "personal-yearly": Product("AdGuard: Personal Annual"),
        "family-monthly": Product("AdGuard: Family Monthly"),
        "family-yearly": Product("AdGuard: Family Annual"),
    }
