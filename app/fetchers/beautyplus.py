"""BeautyPlus — App Store Türkiye, uygulama içi satın almalar.

Sadece "Pro" okunur. "Premium" adı birkaç farklı fiyatla geçer (eski aboneler); okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class BeautyPlusFetcher(AppStoreFetcher):
    service_slug = "beautyplus"
    url = "https://apps.apple.com/tr/app/beautyplus-selfie-photo-editor/id622434129"
    plans = (
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "pro-monthly": Product("BeautyPlus Pro - Monthly"),
        "pro-yearly": Product("BeautyPlus Pro - Annual"),
    }
