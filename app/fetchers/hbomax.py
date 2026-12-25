"""HBO Max — resmi Türkiye ana sayfasındaki paket seçici (hbomax.com/tr/tr).

Paket kartları sunucuda üretilir: data-testid="plan-card" içinde "plan-card-title" (paket adı)
ve "price-container" ("₺259,90 / ay"). Sayfa açıldığında "Aylık" sekmesi seçilidir; yıllık
fiyatlar sekmeye tıklanınca JavaScript ile yüklenir.

İkinci sayfa: "Sözleşme Öncesi Bilgiler" (hbomax.com/tr/tr/pre-contractual-info). Ücret tablosunda her
paketin kampanyasız aylık ve yıllık fiyatı yazar ("Standart (yıllık) | 2.590,80 TL/yıl"). Yıllık fiyatlar
buradan okunur; aylık fiyat sadece kart kampanyalı olduğu için okunamadıysa buradan alınır.

Okunmayan kartlar (tahmin edilmez; sebep kontrol raporunda görünür):
- Rozetli kart (ör. "TANIŞMA TEKLİFİ"), indirim/teklif metni veya birden fazla fiyat: kampanya
- "/ ay" etiketi olmayan fiyat
- Aynı paket adı birden fazla kartta
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

# Sayfadaki kart başlığı → veritabanındaki paket adı
CARD_TO_PLAN = {"Reklamlı Temel": "Reklamlı Temel", "Standart": "Standart", "Özel": "Özel (4K)"}
_PRICE = re.compile(r"^₺\s?(\d{1,3}(?:\.\d{3})*(?:,\d{2})?)\s*/\s*ay$")
_CAMPAIGN = re.compile(r"indirim|teklif|kampanya|süreyle|ilk \d+ ay|yeni abone", re.I)

CONTRACT_URL = "https://www.hbomax.com/tr/tr/pre-contractual-info"
_CONTRACT_NAME = re.compile(r"^(Reklamlı Temel|Standart|Özel) \((aylık|yıllık)\)$")
_CONTRACT_PRICE = re.compile(r"^(\d{1,3}(?:\.\d{3})*,\d{2}) TL/(ay|yıl)$")


def _text(node) -> str:
    return " ".join(node.text().replace("\xa0", " ").split())


class HBOMaxFetcher(Fetcher):
    service_slug = "hbo-max"
    url = "https://www.hbomax.com/tr/tr"
    extra_urls = (CONTRACT_URL,)
    optional_pages = {extra_urls[0]: ("reklamli-temel-yearly", "standart-yearly", "ozel-yearly")}
    plans = (
        PlanSpec(key="reklamli-temel", name="Reklamlı Temel", period=Period.MONTHLY),
        PlanSpec(key="standart", name="Standart", period=Period.MONTHLY),
        PlanSpec(key="ozel", name="Özel (4K)", period=Period.MONTHLY),
        PlanSpec(key="reklamli-temel-yearly", name="Reklamlı Temel", period=Period.YEARLY),
        PlanSpec(key="standart-yearly", name="Standart", period=Period.YEARLY),
        PlanSpec(key="ozel-yearly", name="Özel (4K)", period=Period.YEARLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        monthly_tab = tree.css_first('button[role="tab"][aria-label="aylık"]')
        if monthly_tab is None or monthly_tab.attributes.get("aria-selected") != "true":
            raise ParseError('"Aylık" sekmesi seçili değil; fiyatların dönemi belli değil.')
        cards = tree.css('[data-testid="plan-card"]')
        if not cards:
            raise ParseError("Paket kartları bulunamadı (sayfa yapısı değişmiş olabilir).")

        by_title: dict[str, list] = {}
        for card in cards:
            title = card.css_first('[data-testid="plan-card-title"]')
            if title is not None:
                by_title.setdefault(_text(title), []).append(card)

        results = []
        for title, plan_name in CARD_TO_PLAN.items():
            spec = next(p for p in self.plans if p.name == plan_name)
            found = by_title.get(title, [])
            if len(found) > 1:
                self.skip(spec.key, f'"{title}" birden fazla kartta; hangisi doğru bilinmez.')
            if len(found) != 1:
                continue
            card = found[0]
            price = card.css_first('[data-testid="price-container"]')
            if price is None:
                continue
            card_text, price_text = _text(card), _text(price)
            if (card.css_first('[data-testid="plan-card-badge"]') is not None or _CAMPAIGN.search(card_text)
                    or price_text.count("₺") != 1):
                self.skip(spec.key, "Kartta kampanya/indirim var; kalıcı fiyat okunmadı.")
                continue
            match = _PRICE.match(price_text)
            if not match:
                continue
            results.append(
                FetchResult(
                    plan_key=spec.key,
                    amount=parse_tr_amount(match[1]),
                    currency=Currency.TRY,
                    period=Period.MONTHLY,
                    raw_snippet=snippet(f"Aylık | {title}: {price_text}"),
                    page_url=url,
                )
            )
        return results

    def parse_contract(self, html: str, url: str) -> list[FetchResult]:
        """Ücret tablosundaki tüm satırlar. Ad ile tutarın dönemi uyuşmayan satır okunmaz."""
        results = []
        for row in LexborHTMLParser(html).css("tr"):
            cells = [_text(td) for td in row.css("td")]
            if len(cells) < 2 or not (name := _CONTRACT_NAME.match(cells[0])) or not (price := _CONTRACT_PRICE.match(cells[1])):
                continue
            period = {"aylıkay": Period.MONTHLY, "yıllıkyıl": Period.YEARLY}.get(name[2] + price[2])
            spec = next((p for p in self.plans if p.name == CARD_TO_PLAN[name[1]] and p.period == period), None)
            if spec is not None:
                results.append(FetchResult(spec.key, parse_tr_amount(price[1]), Currency.TRY, period,
                                           snippet(f"Sözleşme öncesi bilgiler | {cells[0]}: {cells[1]}"), url))
        return results

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        (home_url, home), (contract_url, contract) = pages
        results = self.parse(home, home_url)
        campaign = set(getattr(self, "skip_reasons", ()))  # kart yapısı bozulursa bu gizlenmez, paket "bulunamadı" kalır
        contract_results = self.parse_optional(self.parse_contract, (contract_url, contract))
        return results + [r for r in contract_results if r.period == Period.YEARLY or r.plan_key in campaign]
