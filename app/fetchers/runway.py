"""Runway — App Store Türkiye, uygulama içi satın almalar.

Ürün adı dönemi açıkça yazar ("Standard - Monthly"). "Unlimited - Monthly" okunmaz: runwayml.com/pricing'de
böyle bir paket artık yok (22.12.2026: Standard, Pro, Max). Kredi paketleri abonelik değildir.
"Pro - Yearly" de okunmaz: App Store onu her açılışta listelemiyor (22.12.2026'da iki kontrolün birinde vardı).
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class RunwayFetcher(AppStoreFetcher):
    service_slug = "runway"
    url = "https://apps.apple.com/tr/app/runway-ai-image-video/id1665024375"
    plans = (
        PlanSpec(key="standard-monthly", name="Standard", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="standard-yearly", name="Standard", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
    )
    products = {
        "standard-monthly": Product("Standard - Monthly"),
        "standard-yearly": Product("Standard - Yearly"),
        "pro-monthly": Product("Pro - Monthly"),
    }
