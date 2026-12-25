"""Bitdefender — App Store Türkiye, uygulama içi satın almalar.

Mobile Security (tek telefon) ve Total Security (birden çok cihaz) okunur.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class BitdefenderFetcher(AppStoreFetcher):
    service_slug = "bitdefender"
    url = "https://apps.apple.com/tr/app/bitdefender-mobile-security/id1255893012"
    plans = (
        PlanSpec(key="mobile-monthly", name="Mobile Security", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="mobile-yearly", name="Mobile Security", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="total-monthly", name="Total Security", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="total-yearly", name="Total Security", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "mobile-monthly": Product("Mobile Security Monthly"),
        "mobile-yearly": Product("Mobile Security Yearly"),
        "total-monthly": Product("Total Security Monthly"),
        "total-yearly": Product("Total Security Yearly"),
    }
