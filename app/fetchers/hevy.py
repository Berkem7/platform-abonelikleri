"""Hevy — App Store Türkiye, uygulama içi satın almalar.

Sadece yıllık okunur: aylık paket iki farklı fiyatla (19,99 ve 29,99 ₺) duruyor, hangisinin güncel olduğu belli değil.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class HevyFetcher(AppStoreFetcher):
    service_slug = "hevy"
    url = "https://apps.apple.com/tr/app/hevy-gym-tracker-workout-log/id1458862350"
    plans = (
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "pro-yearly": Product("Hevy Pro - Yearly"),
    }
