"""Duolingo — App Store Türkiye, uygulama içi satın almalar (iPhone ve iPad sayfası).

Sadece Super Aile planı okunur: listede tek fiyatlıdır ve Duolingo'nun resmi yıllık raporu aile planının
sadece yıllık satıldığını yazar. "Super Duolingo" aynı adla beş ayrı fiyatla geçer; hangisinin güncel yıllık
fiyat olduğu sayfadan anlaşılmaz, okunmaz. App Store bu uygulamanın listesini her açılışta değiştirir (bazen
sadece oyun içi ürünler görünür); bu yüzden aynı uygulamanın iPad sayfasına da bakılır, paket hangisinde
görünürse oradan okunur. İki sayfa farklı fiyat gösterirse okunmaz. İkisinde de yoksa ve bu günlerce sürmedikçe
admin'e haber gitmez. Max satıştan kalktı (3 Kasım 2026 hissedar mektubu).
"""

from app.fetchers.app_store import AppStoreFetcher, Product, in_app_purchases
from app.fetchers.base import FetchResult, NotListedError, ParseError, PlanSpec
from app.models.enums import Channel, Period


class DuolingoFetcher(AppStoreFetcher):
    service_slug = "duolingo"
    url = "https://apps.apple.com/tr/app/duolingo-language-chess/id570060128"
    extra_urls = (f"{url}?platform=ipad",)
    optional_pages = {extra_urls[0]: ()}  # aynı paketin ikinci kaynağı: alınamazsa ilk sayfa yeter
    plans = (PlanSpec(key="family-yearly", name="Super Aile", period=Period.YEARLY, channel=Channel.APP_STORE),)
    products = {"family-yearly": Product("Super Duolingo - Family Plan")}

    def _read(self, html: str, url: str) -> list[FetchResult]:
        if self.products["family-yearly"].name not in in_app_purchases(html, url):
            return []
        results = self.parse(html, url)
        if not results:
            raise ParseError("Super Aile listede birden fazla fiyatla geçiyor; hangisi güncel belli değil.")
        return results

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (url, html), ipad = pages
        results = self._read(html, url) + self.parse_optional(self._read, ipad)
        if not results:
            raise NotListedError("App Store bu açılışta Super Aile paketini listelemedi (listesi değişken).")
        if len({r.amount for r in results}) > 1:
            raise ParseError("Super Aile fiyatı iPhone ve iPad sayfalarında farklı; hangisi güncel belli değil.")
        return results[:1]
