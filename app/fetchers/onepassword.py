"""1Password — App Store Türkiye, uygulama içi satın almalar.

Bireysel ve aile paketleri okunur; "Teams" iş yerleri içindir.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class OnePasswordFetcher(AppStoreFetcher):
    service_slug = "1password"
    url = "https://apps.apple.com/tr/app/1password-password-manager/id1511601750"
    plans = (
        PlanSpec(key="individual-monthly", name="Bireysel", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="individual-yearly", name="Bireysel", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="family-monthly", name="Aile", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="family-yearly", name="Aile", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "individual-monthly": Product("1Password Individual Monthly"),
        "individual-yearly": Product("1Password Individual Annual"),
        "family-monthly": Product("1Password Family Monthly"),
        "family-yearly": Product("1Password Family Annual"),
    }
