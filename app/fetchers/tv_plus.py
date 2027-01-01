"""TV+ — App Store Türkiye, uygulama içi satın almalar (iPhone ve iPad sayfası).

Sadece adında dönem yazan ürünler okunur. Diğer "Premium" ürünleri dönem yazmaz veya birden fazla fiyatlıdır.
App Store bu uygulamanın listesini her açılışta değiştirebilir (bazen sadece kiralık filmler görünür); bu yüzden
iPad sayfasına da bakılır. Paket ikisinde de yoksa okunmaz; bu günlerce sürmedikçe admin'e haber gitmez.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, NotListedError, PlanSpec
from app.models.enums import Channel, Period


class TVPlusFetcher(AppStoreFetcher):
    service_slug = "tv-plus"
    url = "https://apps.apple.com/tr/app/tv-movies-series-live-tv/id835880015"
    extra_urls = (f"{url}?platform=ipad",)
    optional_pages = {extra_urls[0]: ()}  # aynı paketlerin ikinci kaynağı
    plans = (
        PlanSpec(key="paket-monthly", name="TV+ Paketi", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="hbo-monthly", name="TV+ Premium x HBO Max", period=Period.MONTHLY, channel=Channel.APP_STORE),
    )
    products = {
        "paket-monthly": Product("TV+ Paketi / Monthly"),
        "hbo-monthly": Product("TV+ Premium x HBO Max / Monthly"),
    }
    turkish_names = {
        "TV+ Paketi / Aylık": "TV+ Paketi / Monthly",
        "TV+ Premium x HBO Max / Aylık": "TV+ Premium x HBO Max / Monthly",
    }

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (url, html), ipad = pages
        results = self.parse(html, url) + self.parse_optional(self.parse, ipad)
        if not results:
            raise NotListedError("App Store bu açılışta TV+ paketlerini listelemedi (listesi değişken).")
        return results  # iki sayfada farklı fiyat varsa ortak doğrulama reddeder
