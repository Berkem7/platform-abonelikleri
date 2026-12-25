"""TOD — App Store Türkiye, uygulama içi satın almalar.

Ürün adları dönemi açıkça yazar. "Süper Lig Aylık Paket" iki fiyatla geçer (₺1.599,00 / ₺1.989,99).
Güncel olan yüksek fiyattır: resmi todtv.com.tr/satinal sayfasının arama motorundaki güncel kopyası aylık
paket için 1990 ₺ gösteriyordu (22 Aralık 2026), eski kopyası 1590 ₺. O sayfa programı reddettiği için okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class TodFetcher(AppStoreFetcher):
    service_slug = "tod"
    url = "https://apps.apple.com/tr/app/tod-spor-dizi-film-i-zle/id1615398541"
    plans = (
        PlanSpec(key="super-lig-monthly", name="Süper Lig paketi", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="spor-monthly", name="Spor Dünyası", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="spor-yearly", name="Spor Dünyası", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "super-lig-monthly": Product("Süper Lig Aylık Paket", "current"),
        "spor-monthly": Product("Spor Dünyası Aylık Paket"),
        "spor-yearly": Product("Spor Dünyası Yıllık"),
    }
