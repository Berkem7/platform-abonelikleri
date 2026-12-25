"""Meta Verified (Instagram/Facebook mavi tik) — App Store Türkiye, Instagram uygulama içi satın almalar.

Ürün adında dönem yazmaz; meta.com/meta-verified uygulama içi fiyatı "/month per profile" olarak verir
(23.12.2026). Plus, Premium ve Max Türkiye listesinde yok.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class MetaVerifiedFetcher(AppStoreFetcher):
    service_slug = "meta-verified"
    url = "https://apps.apple.com/tr/app/instagram/id389801252"
    plans = (
        PlanSpec(key="standard-monthly", name="Standard", period=Period.MONTHLY, channel=Channel.APP_STORE),
    )
    products = {
        "standard-monthly": Product("Meta Verified Standard"),
    }
