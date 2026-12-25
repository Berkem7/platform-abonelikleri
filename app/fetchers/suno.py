"""Suno — App Store Türkiye, uygulama içi satın almalar.

"Pro Plan" ve "Premier Plan" ikişer fiyatla geçer: aylık ve 10 katı yıllık. suno.com/pricing iki paketi de
aylık ve yıllık satar (22.12.2026: Pro 10 $, Premier 30 $). Platinum App Store'da yoktur; kredi paketleri abonelik değildir.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class SunoFetcher(AppStoreFetcher):
    service_slug = "suno"
    url = "https://apps.apple.com/tr/app/suno-songs-music-maker/id6480136315"
    plans = (
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="premier-monthly", name="Premier", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="premier-yearly", name="Premier", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "pro-monthly": Product("Pro Plan", "monthly"),
        "pro-yearly": Product("Pro Plan", "yearly"),
        "premier-monthly": Product("Premier Plan", "monthly"),
        "premier-yearly": Product("Premier Plan", "yearly"),
    }
