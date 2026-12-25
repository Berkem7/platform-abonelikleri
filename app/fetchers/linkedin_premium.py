"""LinkedIn Premium — App Store Türkiye, uygulama içi satın almalar.

"Premium Career" iki fiyatla geçer (₺109,99 / ₺659,99). LinkedIn'in resmi sayfası
(premium.linkedin.com/careers/career) yıllık ödemenin aylığa göre %50 ucuz olduğunu yazar; yani yıllık,
aylığın 6 katıdır. İki fiyat bu orana uyuyorsa ayrılır, uymuyorsa okunmaz. O sayfada TL fiyatı yoktur.

App Store bazı açılışlarda bu paketler yerine eski ürün adlarını listeler ("Job Seeker Basic", "Executive"...);
onlar okunmaz. Bu yüzden iPad sayfasına da bakılır. Premium Career ikisinde de yoksa fiyat aynen kalır; bu
günlerce sürmedikçe admin'e haber gitmez.
"""

from decimal import Decimal

from app.fetchers.app_store import AppStoreFetcher, Product, in_app_purchases
from app.fetchers.base import FetchResult, NotListedError, ParseError, PlanSpec
from app.models.enums import Channel, Period

HALF_PRICE_YEAR = (Decimal("5.8"), Decimal("6.2"))


class LinkedInPremiumFetcher(AppStoreFetcher):
    service_slug = "linkedin-premium"
    url = "https://apps.apple.com/tr/app/linkedin-job-search-career/id288429040"
    extra_urls = (f"{url}?platform=ipad",)
    optional_pages = {extra_urls[0]: ()}  # aynı paketlerin ikinci kaynağı
    plans = (
        PlanSpec(key="career-monthly", name="Career", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="career-yearly", name="Career", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "career-monthly": Product("Premium Career", "monthly", HALF_PRICE_YEAR),
        "career-yearly": Product("Premium Career", "yearly", HALF_PRICE_YEAR),
    }

    def _read(self, html: str, url: str) -> list[FetchResult]:
        if "Premium Career" not in in_app_purchases(html, url):
            return []
        results = self.parse(html, url)
        if not results:
            raise ParseError("Premium Career fiyatları aylık/yıllık olarak ayrılamadı; hangisi güncel belli değil.")
        return results

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (url, html), ipad = pages
        results = self._read(html, url) + self.parse_optional(self._read, ipad)
        if not results:
            raise NotListedError("App Store bu açılışta Premium Career paketini listelemedi (listesi değişken).")
        return results  # iki sayfada farklı fiyat varsa ortak doğrulama reddeder
