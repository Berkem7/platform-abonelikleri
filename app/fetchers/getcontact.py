"""Getcontact — App Store Türkiye, uygulama içi satın almalar.

Sadece yıllık okunur: aylık paket aynı anda iki ayrı fiyatla (59,99 ve 69,00 ₺) duruyor, hangisinin güncel olduğu belli değil.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class GetcontactFetcher(AppStoreFetcher):
    service_slug = "getcontact"
    url = "https://apps.apple.com/tr/app/getcontact-spam-caller-id/id1010631459"
    plans = (
        PlanSpec(key="premium-yearly", name="Premium", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "premium-yearly": Product("Getcontact Premium Annual"),
    }
