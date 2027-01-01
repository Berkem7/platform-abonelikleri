"""Canva — App Store Türkiye, uygulama içi satın almalar.

Ürün adları dönemi açıkça yazar. "Canva Pro" aynı dönemde iki fiyatla geçer (₺99,99 / ₺239,99).
Güncel olan yüksek fiyattır: canva.com/tr_tr/ucretlendirme 22 Aralık 2026'da Pro için aylık 240 ₺
gösteriyordu. O sayfa programa bot doğrulaması gösterdiği için otomatik okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class CanvaFetcher(AppStoreFetcher):
    service_slug = "canva"
    url = "https://apps.apple.com/tr/app/canva-ai-video-photo-editor/id897446215"
    plans = (
        PlanSpec(key="pro-monthly", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
        PlanSpec(key="teams-monthly", name="Takımlar", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="business-monthly", name="Business", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="business-yearly", name="Business", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "pro-monthly": Product("Canva Pro - Monthly", "current"),
        "pro-yearly": Product("Canva Pro - Yearly", "current"),
        "teams-monthly": Product("Canva Teams - Monthly"),
        "business-monthly": Product("Canva Business - Monthly"),
        "business-yearly": Product("Canva Business - Yearly"),
    }
    turkish_names = {
        "Canva Pro - Aylık": "Canva Pro - Monthly",
        "Canva Pro - Aylık Ödeme": "Canva Pro - Monthly",
        "Canva Pro - Yıllık": "Canva Pro - Yearly",
        "Canva Pro - Yıllık ödeme": "Canva Pro - Yearly",
        "Ekipler İçin Canva - Aylık": "Canva Teams - Monthly",
        "Canva Business - Aylık Ödeme": "Canva Business - Monthly",
        "Canva Business - Yıllık ödeme": "Canva Business - Yearly",
    }
