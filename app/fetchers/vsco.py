"""VSCO — App Store Türkiye, uygulama içi satın almalar.

Ürün adı paketi ve dönemi açıkça yazar.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class VscoFetcher(AppStoreFetcher):
    service_slug = "vsco"
    url = "https://apps.apple.com/tr/app/vsco-photo-editor/id588013838"
    plans = (
        PlanSpec(key="plus-monthly", name="Plus", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="plus-yearly", name="Plus", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "plus-monthly": Product("Monthly Plus"),
        "plus-yearly": Product("Yearly Plus"),
        "pro-monthly": Product("Monthly Pro"),
        "pro-yearly": Product("Yearly Pro"),
    }
    turkish_names = {
        "Aylık Pro": "Monthly Pro",
        "Yıllık Pro": "Yearly Pro",
    }
