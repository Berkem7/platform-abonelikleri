"""InShot — App Store Türkiye, uygulama içi satın almalar.

Ürün adı paketi ve dönemi açıkça yazar. Tek seferlik ürünler (ömür boyu, filtre paketleri)
okunmaz. iPhone sayfası her açılışta başka 10 ürün gösterebiliyor; abonelikler iPad sayfasında durduğu için oradan okunur.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class InShotFetcher(AppStoreFetcher):
    service_slug = "inshot"
    url = "https://apps.apple.com/tr/app/inshot-ai-video-editor/id997362197?platform=ipad"
    plans = (
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "pro-monthly": Product("InShot Pro - Monthly"),
        "pro-yearly": Product("InShot Pro - Yearly"),
    }
    turkish_names = {
        "InShot Pro - Aylık": "InShot Pro - Monthly",
        "InShot Pro - Yıllık": "InShot Pro - Yearly",
    }
