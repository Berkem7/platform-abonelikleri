"""Poe — App Store Türkiye, uygulama içi satın almalar.

Ürün adı paketi ve dönemi açıkça yazar ("Poe Monthly Subscription - Basic"). Paket adı yazmayan
"Poe Monthly Subscription" / "Poe Yearly Subscription" ürünlerinin hangi paket olduğu belli değildir, okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class PoeFetcher(AppStoreFetcher):
    service_slug = "poe"
    url = "https://apps.apple.com/tr/app/poe-fast-ai-chat/id1640745955"
    plans = (
        PlanSpec(key="basic-monthly", name="Basic", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="basic-yearly", name="Basic", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="plus-monthly", name="Plus", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="plus-yearly", name="Plus", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "basic-monthly": Product("Poe Monthly Subscription - Basic"),
        "basic-yearly": Product("Poe Annual Subscription - Basic"),
        "plus-monthly": Product("Poe Monthly Subscription - Plus"),
        "plus-yearly": Product("Poe Annual Subscription - Plus"),
    }
