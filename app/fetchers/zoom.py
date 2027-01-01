"""Zoom — App Store Türkiye, uygulama içi satın almalar.

Ürün adı paketi ve dönemi açıkça yazar. "My Notes" ayrı bir eklentidir, okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class ZoomFetcher(AppStoreFetcher):
    service_slug = "zoom"
    url = "https://apps.apple.com/tr/app/zoom-workplace/id546505307"
    plans = (
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "pro-monthly": Product("Zoom Workplace Pro (Monthly)"),
        "pro-yearly": Product("Zoom Workplace Pro (Annual)"),
    }
    turkish_names = {
        "Zoom Workplace Pro (Aylık)": "Zoom Workplace Pro (Monthly)",
        "Zoom Workplace Pro (Yıllık)": "Zoom Workplace Pro (Annual)",
    }
