"""Babbel — App Store Türkiye, uygulama içi satın almalar.

Ürün adı dönemi açıkça yazar (12 ay). Tek dil paketleri dile göre değiştiği için okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class BabbelFetcher(AppStoreFetcher):
    service_slug = "babbel"
    url = "https://apps.apple.com/tr/app/babbel-language-learning/id829587759"
    plans = (
        PlanSpec(key="all-yearly", name="Tüm Diller", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "all-yearly": Product("All Languages – 12-month plan"),
    }
