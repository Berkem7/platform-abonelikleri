"""Diyetkolik — App Store Türkiye, uygulama içi satın almalar.

Üyeliğin aylığı ve yıllığı okunur. "Discounted" (indirimli), diyet planı ve 3 aylık ürünler okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class DiyetkolikFetcher(AppStoreFetcher):
    service_slug = "diyetkolik"
    url = "https://apps.apple.com/tr/app/diyetkolik-kalori-hesaplama/id558076089"
    plans = (
        PlanSpec(key="premium-monthly", name="Premium", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="premium-yearly", name="Premium", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "premium-monthly": Product("Monthly"),
        "premium-yearly": Product("Yearly Subscription"),
    }
    turkish_names = {
        "1 Aylık Abonelik": "Monthly",
        "Yıllık Abonelik": "Yearly Subscription",
    }
