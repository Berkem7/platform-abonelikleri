"""D-Smart GO — App Store Türkiye, uygulama içi satın almalar.

Ürün adı paketi ve dönemi açıkça yazar. Sitesi giriş yapmadan fiyat göstermez.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class DSmartGoFetcher(AppStoreFetcher):
    service_slug = "d-smart-go"
    url = "https://apps.apple.com/tr/app/d-smart-go/id1108058778"
    plans = (
        PlanSpec(key="film-dizi-monthly", name="Film-Dizi", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="film-dizi-yearly", name="Film-Dizi", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="mega-monthly", name="Mega", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="mega-yearly", name="Mega", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "film-dizi-monthly": Product("Aylık Film-Dizi Paketi"),
        "film-dizi-yearly": Product("Yıllık Film-Dizi Paketi"),
        "mega-monthly": Product("Aylık Mega Paket"),
        "mega-yearly": Product("Yıllık Mega Paket"),
    }
