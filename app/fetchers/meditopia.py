"""Meditopia — App Store Türkiye, uygulama içi satın almalar.

Haftalık, 3 aylık ve "Promo" ürünler okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class MeditopiaFetcher(AppStoreFetcher):
    service_slug = "meditopia"
    url = "https://apps.apple.com/tr/app/meditopia-sleep-meditation/id1190294015"
    plans = (
        PlanSpec(key="premium-monthly", name="Premium", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="premium-yearly", name="Premium", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "premium-monthly": Product("Meditopia Premium Monthly"),
        "premium-yearly": Product("Meditopia Premium Annual"),
    }
    # Türkçe sayfadaki "Meditopia Premium Yıllık" yazılmaz: aynı ad kampanya fiyatında da geçiyor
    turkish_names = {
        "Meditopia Premium Aylık": "Meditopia Premium Monthly",
    }
