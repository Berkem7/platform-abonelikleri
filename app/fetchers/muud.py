"""Muud — App Store Türkiye, uygulama içi satın almalar.

Bireysel, Öğrenci, Duo ve Aile ürünlerinin adında dönem yazmaz; muud.com.tr aynı tutarları "Aylık" olarak satar
(23.12.2026). "İlk Ay ₺0" süreli teklif, haftalık ve eski ürünler okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class MuudFetcher(AppStoreFetcher):
    service_slug = "muud"
    url = "https://apps.apple.com/tr/app/muud-m%C3%BCzik-dinle-indir/id416551514"
    plans = (
        PlanSpec(key="bireysel-monthly", name="Bireysel", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="ogrenci-monthly", name="Öğrenci", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="duo-monthly", name="Duo", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="aile-monthly", name="Aile", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="bireysel-yearly", name="Bireysel", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "bireysel-monthly": Product("Muud Müzik Premium"),
        "ogrenci-monthly": Product("Muud Müzik Premium Öğrenci"),
        "duo-monthly": Product("Muud Müzik Premium Duo"),
        "aile-monthly": Product("Muud Müzik Premium Aile"),
        "bireysel-yearly": Product("Muud Premium 12 Aylık"),
    }
