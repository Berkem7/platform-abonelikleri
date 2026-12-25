"""Picsart — App Store Türkiye, uygulama içi satın almalar.

Sadece "Pro" aylık okunur: picsart.com'daki güncel aylık fiyatla aynı düzeydedir. Listedeki "Gold" ve "Plus" sitede
artık satılmıyor, yıllık Pro ise sitede kampanyayla satıldığı için normal fiyatı doğrulanamıyor; okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class PicsartFetcher(AppStoreFetcher):
    service_slug = "picsart"
    url = "https://apps.apple.com/tr/app/picsart-ai-photo-editor-video/id587366035"
    plans = (
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
    )
    products = {
        "pro-monthly": Product("Picsart Pro Monthly"),
    }
