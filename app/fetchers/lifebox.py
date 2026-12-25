"""lifebox — App Store Türkiye, uygulama içi satın almalar.

mylifebox.com sadece 250 GB ve 2,5 TB paketlerini aynı aylık tutarlarla satar (23.12.2026). App Store
listesindeki 50, 100 ve 500 GB eski abonelerin paketleridir, okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class LifeboxFetcher(AppStoreFetcher):
    service_slug = "lifebox"
    url = "https://apps.apple.com/tr/app/lifebox-storage-backup/id665036334"
    plans = (
        PlanSpec(key="250gb-monthly", name="250 GB", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="2-5tb-monthly", name="2,5 TB", period=Period.MONTHLY, channel=Channel.APP_STORE),
    )
    products = {
        "250gb-monthly": Product("250 GB"),
        "2-5tb-monthly": Product("2,5 TB"),
    }
