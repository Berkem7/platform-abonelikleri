"""Todoist — App Store Türkiye, uygulama içi satın almalar.

"Todoist Pro Legacy" eski abonelerin ürünüdür, okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class TodoistFetcher(AppStoreFetcher):
    service_slug = "todoist"
    url = "https://apps.apple.com/tr/app/todoist-to-do-list-calendar/id572688855"
    plans = (
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "pro-monthly": Product("Todoist Pro - Monthly"),
        "pro-yearly": Product("Todoist Pro - Yearly"),
    }
    turkish_names = {
        "Todoist Pro - Aylık": "Todoist Pro - Monthly",
        "Todoist Pro - Yıllık": "Todoist Pro - Yearly",
    }
