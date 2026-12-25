"""Crunchyroll — App Store Türkiye, uygulama içi satın almalar.

"Mega Fan [Monthly]" / "Mega Fan [Annual]" dönemi açıkça yazar. "Fan" ürününün adında dönem yoktur: tutarı
Mega Fan aylığın yarısı ile kendisi arasındaysa aylıktır (yıllığı bunun kat kat üstünde olurdu), değilse okunmaz.
"Ultimate Fan" ve "Membership" ürünleri eski abonelerin fiyatlarıdır (Mega Fan'dan ucuz), okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, PlanSpec
from app.models.enums import Channel, Period


class CrunchyrollFetcher(AppStoreFetcher):
    service_slug = "crunchyroll"
    url = "https://apps.apple.com/tr/app/crunchyroll/id329913454"
    plans = (
        PlanSpec(key="fan-monthly", name="Fan", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="mega-fan-monthly", name="Mega Fan", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="mega-fan-yearly", name="Mega Fan", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "fan-monthly": Product("Fan"),
        "mega-fan-monthly": Product("Mega Fan [Monthly]"),
        "mega-fan-yearly": Product("Mega Fan [Annual]"),
    }

    def parse(self, html: str, url: str) -> list[FetchResult]:
        results = super().parse(html, url)
        amounts = {r.plan_key: r.amount for r in results}
        fan, mega = amounts.get("fan-monthly"), amounts.get("mega-fan-monthly")
        if fan is not None and (mega is None or not mega / 2 <= fan < mega):
            self.skip("fan-monthly", "Fan ürününün dönemi doğrulanamadı (Mega Fan aylıkla tutarlı değil)")
            results = [r for r in results if r.plan_key != "fan-monthly"]
        return results
