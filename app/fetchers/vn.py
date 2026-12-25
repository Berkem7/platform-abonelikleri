"""VN Video Editör — App Store Türkiye, uygulama içi satın almalar.

Aylık ve yıllık aynı adla ("VN Pro") iki fiyatla durur; büyük olan yıllıktır. Yapay zekâ kredileri abonelik değildir.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class VnFetcher(AppStoreFetcher):
    service_slug = "vn"
    url = "https://apps.apple.com/tr/app/vn-photo-video-editor/id1343581380"
    plans = (
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "pro-monthly": Product("VN Pro", pick="monthly"),
        "pro-yearly": Product("VN Pro", pick="yearly"),
    }
