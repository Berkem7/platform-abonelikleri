"""Telegram Premium — App Store Türkiye (apps.apple.com/tr/app/telegram-messenger/id686449807).

Telegram'ın web sayfasında fiyat yazmaz. App Store'daki uygulama içi satın almalardan okunur:
  "Telegram Premium Annual" → Yıllık
  "Telegram Premium"        → Aylık
İSTİSNA: "Telegram Premium" adı dönemi yazmaz. Aylık sayılması site sahibinin kararıdır (22.12.2026).
Bu yüzden ek kontrol yapılır: yıllık fiyat aylıktan büyük ve 12 aylıktan küçük olmalı; aksi halde
(ör. ürün adı başka döneme verilmişse) aylık okunmaz.
"1x Telegram Premium (One Week)" ve Telegram Stars okunmaz.
"""

import re
from decimal import Decimal

from app.fetchers.app_store import NOT_LISTED, in_app_purchases
from app.fetchers.base import Fetcher, FetchResult, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Channel, Currency, Period

MONTHLY, YEARLY = "Telegram Premium", "Telegram Premium Annual"
_TRY = re.compile(r"^₺(\d{1,3}(?:\.\d{3})*,\d{2})$")


class TelegramPremiumFetcher(Fetcher):
    service_slug = "telegram-premium"
    url = "https://apps.apple.com/tr/app/telegram-messenger/id686449807"
    plans = (
        PlanSpec(key="monthly", name="Aylık", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="yearly", name="Yıllık", period=Period.YEARLY, channel=Channel.APP_STORE),
    )

    def _price(self, key: str, product: str, purchases: dict[str, set[str]]) -> Decimal | None:
        prices = purchases.get(product, set())
        if len(prices) != 1 or not (match := _TRY.match(next(iter(prices)))):
            self.skip(key, NOT_LISTED if product not in purchases else f'"{product}" tek ve TL fiyatla bulunamadı.')
            return None
        return parse_tr_amount(match[1])

    def parse(self, html: str, url: str) -> list[FetchResult]:
        purchases = in_app_purchases(html, url)
        monthly = self._price("monthly", MONTHLY, purchases)
        yearly = self._price("yearly", YEARLY, purchases)
        if monthly is not None and (yearly is None or not monthly < yearly < monthly * 12):
            self.skip("monthly", '"Telegram Premium" fiyatının aylık olduğu yıllık fiyatla doğrulanamadı.')
            monthly = None
        return [
            FetchResult(key, amount, Currency.TRY, period,
                        snippet(f"App Store uygulama içi: {product} {next(iter(purchases[product]))}"), url)
            for key, product, amount, period in (
                ("monthly", MONTHLY, monthly, Period.MONTHLY), ("yearly", YEARLY, yearly, Period.YEARLY))
            if amount is not None
        ]
