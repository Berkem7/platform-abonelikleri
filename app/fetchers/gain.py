"""GAİN — App Store Türkiye, uygulama içi satın almalar.

Ürün adı dönemi açıkça yazar. gain.tv sadece kampanya fiyatı gösterdiği için kullanılmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class GainFetcher(AppStoreFetcher):
    service_slug = "gain"
    url = "https://apps.apple.com/tr/app/gai-n/id1516180910"
    plans = (
        PlanSpec(key="monthly", name="Standart", period=Period.MONTHLY, channel=Channel.APP_STORE),
    )
    products = {
        "monthly": Product("Aylık Abonelik"),
    }
