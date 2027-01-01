"""Goodnotes — App Store Türkiye, uygulama içi satın almalar.

Essential ve Pro sadece yıllık satılır (goodnotes.com/pricing, 23.12.2026). "AI Pass" bir pakete ek olarak
alınan eklentidir, tek başına abonelik değildir; okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class GoodnotesFetcher(AppStoreFetcher):
    service_slug = "goodnotes"
    url = "https://apps.apple.com/tr/app/goodnotes-ai-notes-docs-pdf/id1444383602"
    plans = (
        PlanSpec(key="essential-yearly", name="Essential", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "essential-yearly": Product("Essential (Yearly)"),
        "pro-yearly": Product("Pro (Yearly)"),
    }
    turkish_names = {
        "Temel (yıllık)": "Essential (Yearly)",
        "Pro (yıllık)": "Pro (Yearly)",
    }
