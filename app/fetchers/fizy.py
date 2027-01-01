"""fizy — iki resmi kaynak:

1. App Store Türkiye: adında dönem yazan öğrenci ürünü (1 ay). "fizy Premium" için liste dönem yazmaz.
2. fizy.com/premium.html paket kartları. Sayfa metinlerini kendi dil dosyasından (tr.json) yükler; okuyucu
   aynı dosyadaki "Sonrasında 69,99 TL/Ay" metinlerini okur. Ücretsiz/indirimli ilk aylar okunmaz.
"""

import json
import re

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Channel, Currency, Period

TEXTS_URL = "https://fizy.com/assets/languages/tr/tr.json"
# Paket → (dil dosyasındaki kart, karttaki ad)
CARDS = {
    "web-individual": ("cardPremium", "Premium"),
    "web-family": ("cardFamily", "Aile"),
    "web-student": ("cardStudent", "Öğrenci"),
    "web-duo": ("cardDuo", "Duo"),
}
_AFTER = re.compile(r"^Sonrasında (\d{1,3}(?:\.\d{3})*,\d{2}) TL/Ay$")


class FizyFetcher(AppStoreFetcher):
    service_slug = "fizy"
    url = "https://apps.apple.com/tr/app/fizy-music-audiobook/id404239912"
    extra_urls = (TEXTS_URL,)
    optional_pages = {extra_urls[0]: (*CARDS,)}
    public_pages = {TEXTS_URL: "https://fizy.com/premium.html"}
    plans = (
        PlanSpec(key="student", name="Öğrenci", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="web-individual", name="Bireysel", period=Period.MONTHLY),
        PlanSpec(key="web-duo", name="Duo", period=Period.MONTHLY),
        PlanSpec(key="web-family", name="Aile", period=Period.MONTHLY),
        PlanSpec(key="web-student", name="Öğrenci", period=Period.MONTHLY),
    )
    products = {
        "student": Product("fizy Premium Student 1 Month"),
    }
    turkish_names = {
        "fizy Premium Öğrenci": "fizy Premium Student 1 Month",
    }

    def parse_web(self, text: str, url: str) -> list[FetchResult]:
        try:
            cards = json.loads(text)["premium"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ParseError("fizy paket metinleri bulunamadı (dosya yapısı değişmiş olabilir).") from exc
        results = []
        for key, (card_name, title) in CARDS.items():
            card = cards.get(card_name, {})
            match = _AFTER.match(card.get("afterPrice", ""))
            if card.get("name") == title and match:
                results.append(FetchResult(key, parse_tr_amount(match[1]), Currency.TRY, Period.MONTHLY,
                                           snippet(f"fizy.com/premium {title}: {match[0]}"), url))
        return results

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (store_url, store), (web_url, web) = pages
        return self.parse(store, store_url) + self.parse_optional(self.parse_web, (web_url, web))
