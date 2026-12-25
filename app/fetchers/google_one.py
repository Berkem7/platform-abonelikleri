"""Google One — resmi plan sayfası (one.google.com/about/plans?hl=tr).

Sayfa sunucuda üretilir. Dönem düğmelerinden "Aylık" (data-period="2") seçili olmalı.
Her plan kartının "Başla" düğmesi plan kimliğini ve fiyatı taşır:
  data-sku-id="g1.100gb" data-formatted-price="₺84,99/ay"
Eşleme SKU'ya göre yapılır (plan adları değişebiliyor; ör. 2 TB planı artık "Google AI Plus (2 TB)"
adıyla satılıyor ama SKU'su aynı: g1.2tb); ek olarak kart metninde paket adı geçmelidir.
Aynı sayfa Google AI (Gemini) servisi için de okunur: GoogleAIFetcher.

Okunmayan (tahmin edilmez): "/ay" etiketsiz veya TL olmayan fiyat, aynı SKU'nun farklı fiyatla
birden fazla kez geçmesi, kart metninde görünen fiyatın düğmedekiyle aynı olmaması.
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_PRICE = re.compile(r"^₺(\d{1,3}(?:\.\d{3})*,\d{2})/ay$")


def _text(node) -> str:
    return " ".join(node.text().replace("\xa0", " ").split())


class GoogleOneFetcher(Fetcher):
    service_slug = "google-one"
    url = "https://one.google.com/about/plans?hl=tr"
    sku_to_plan = {"g1.100gb": ("basic-100gb", "Basic (100 GB)"), "g1.2tb": ("2tb", "2 TB")}

    @property
    def plans(self) -> tuple[PlanSpec, ...]:
        return tuple(PlanSpec(key=key, name=name, period=Period.MONTHLY) for key, name in self.sku_to_plan.values())

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        monthly = [b for b in tree.css('button[data-period="2"]') if _text(b) == "Aylık"]
        if len(monthly) != 1 or monthly[0].attributes.get("aria-pressed") != "true":
            raise ParseError('"Aylık" dönemi seçili değil; fiyatların dönemi belli değil.')
        buttons = tree.css("button[data-sku-id][data-formatted-price]")
        if not buttons:
            raise ParseError("Plan düğmeleri (data-sku-id) bulunamadı (sayfa yapısı değişmiş olabilir).")

        prices: dict[str, set[str]] = {}
        cards: dict[str, str] = {}
        for button in buttons:
            sku = button.attributes["data-sku-id"]
            prices.setdefault(sku, set()).add(button.attributes["data-formatted-price"])
            cards.setdefault(sku, " ".join(button.parent.text(separator=" ").replace("\xa0", " ").split()))

        results = []
        for sku, (key, name) in self.sku_to_plan.items():
            found = prices.get(sku, set())
            if len(found) > 1:
                self.skip(key, f"{sku} için birden fazla farklı fiyat var; hangisi doğru bilinmez.")
            if len(found) != 1:
                continue
            price_text = found.pop()
            match = _PRICE.match(price_text)
            if not match or price_text not in cards[sku] or name not in cards[sku]:
                continue
            results.append(
                FetchResult(
                    plan_key=key,
                    amount=parse_tr_amount(match[1]),
                    currency=Currency.TRY,
                    period=Period.MONTHLY,
                    raw_snippet=snippet(f"{sku}: {cards[sku][:80]}"),
                    page_url=url,
                )
            )
        return results


SUBSCRIPTIONS_URL = "https://gemini.google/tr/subscriptions/?hl=tr"
_CARD_PRICE = re.compile(r"₺\s?(\d{1,3}(?:\.\d{3})*,\d{2}) TRY ?/ ?ay")
_ULTRA_PRICE = re.compile(_CARD_PRICE.pattern + r": AI Pro.ya kıyasla (\d+) kat")
_FOOTNOTE = re.compile(r"\s?\d$")  # "Google AI Plus1": sayfa bazen adın sonuna dipnot numarası koyuyor
OFFER_URL = "https://support.google.com/googleone/answer/17422238?hl=tr"
_OFFER_TIME = "en fazla 4 yıl"
_EXCLUDED = re.compile(r"\(([^)]*) hariç\)")
_TL = re.compile(r"₺\s?\d[\d.,]*|\d[\d.,]*\s?(?:₺|TL\b)")


class GoogleAIFetcher(GoogleOneFetcher):
    """Google AI (Gemini) abonelikleri: Plus (2 TB) ve Pro aynı Google One plan sayfasında satılır.

    Plus (400 GB) ve Ultra o sayfada yok; Gemini'ın Türkiye abonelik sayfasındaki kartlardan okunur. Ultra'nın iki
    fiyatı tek karttadır ve kullanım sınırına göre ayrılır ("AI Pro'ya kıyasla 5 kat / 20 kat").

    Öğrenci paketlerinin fiyatı sadece Google girişiyle görünür (one.google.com/ai-student), okunmaz. Google'ın herkese
    açık öğrenci yazısından her kontrolde teklifin sürdüğüne bakılır: paket yazıda duruyor mu, süre aynı mı, Türkiye
    dahil mi. Yazıda bir gün TL fiyat çıkarsa o da bildirilir.
    """

    service_slug = "google-ai"
    sku_to_plan = {"g1.2tb": ("google-ai-plus", "Google AI Plus (2 TB)"), "g1.2tb.ai": ("google-ai-pro", "Google AI Pro")}
    card_plans = {
        "google-ai-plus-400gb": "Google AI Plus (400 GB)",
        "google-ai-ultra-5x": "Google AI Ultra 5x",
        "google-ai-ultra-20x": "Google AI Ultra 20x",
    }
    extra_urls = (OFFER_URL, SUBSCRIPTIONS_URL)
    optional_pages = {OFFER_URL: (), SUBSCRIPTIONS_URL: tuple(card_plans)}  # biri okunamazsa diğer fiyatlar yine okunur
    offer_plans = (
        PlanSpec(key="pro-student", name="Google AI Pro Öğrenci", period=Period.MONTHLY),
        PlanSpec(key="pro-youtube-student", name="Google AI Pro + YouTube Premium Öğrenci", period=Period.MONTHLY),
    )

    @property
    def plans(self) -> tuple[PlanSpec, ...]:
        return (*super().plans, *(PlanSpec(key=k, name=n, period=Period.MONTHLY) for k, n in self.card_plans.items()))

    def trim_page(self, url: str, text: str) -> str:
        if url != OFFER_URL:
            return text
        article = LexborHTMLParser(text).css_first(".article-content-container")  # sayfanın kalanı 1,7 MB'lık menü ve kod
        return article.html if article else text

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        self.parse_optional(self._read_offers, pages[1])
        return self.parse(pages[0][1], pages[0][0]) + self.parse_optional(self._read_cards, pages[2])

    def _read_cards(self, html: str, url: str) -> list[FetchResult]:
        """Sınıf adlarının sonu her yayında değişir (_cardLogoText_1stk3_141); baş kısmına bakılır."""
        prices: dict[str, set[str]] = {}
        for name in LexborHTMLParser(html).css('div[class*="_cardLogoText_"]'):
            card, plan = name.parent.parent, _FOOTNOTE.sub("", _text(name))
            title, note, eyebrow = (
                " ".join(_text(n) for n in card.css(f'div[class*="{part}"]'))
                for part in ("_cardPricingTitle_", "_cardPricingSubtitle_", "_cardPricingEyebrow_")
            )
            price = _CARD_PRICE.fullmatch(title)
            if plan == "Google AI Plus" and "400 GB" in _text(card):
                if price and not eyebrow and "₺" not in note:
                    prices.setdefault("google-ai-plus-400gb", set()).add(price[1])
                else:
                    self.skip("google-ai-plus-400gb", "Kartta ikinci bir fiyat veya kampanya yazısı var.")
            elif plan == "Google AI Ultra":
                levels = {level: amount for amount, level in _ULTRA_PRICE.findall(note)}
                if price and levels.keys() == {"5", "20"} and levels["5"] == price[1] and note.count("₺") == 2:
                    for level, amount in levels.items():
                        prices.setdefault(f"google-ai-ultra-{level}x", set()).add(amount)
                else:
                    self.skip("google-ai-ultra-5x", "Ultra kartının yazılışı değişmiş; iki fiyat ayırt edilemiyor.")
                    self.skip("google-ai-ultra-20x", "Ultra kartının yazılışı değişmiş; iki fiyat ayırt edilemiyor.")
        if not prices and not getattr(self, "skip_reasons", {}):
            raise ParseError("Plus ve Ultra kartları bulunamadı (sayfa yapısı değişmiş olabilir).")
        return [
            FetchResult(plan_key=key, amount=parse_tr_amount(amount), currency=Currency.TRY, period=Period.MONTHLY,
                        raw_snippet=snippet(f"{self.card_plans[key]}: ₺{amount} TRY/ay"), page_url=url)
            for key, amounts in prices.items() if len(amounts) == 1 for amount in amounts
        ]

    def _read_offers(self, html: str, url: str) -> list[FetchResult]:
        """Her teklif açılır bir başlık (a.zippy) ve hemen ardındaki kutudadır."""
        sections: dict[str, str] = {}
        for heading in LexborHTMLParser(html).css(".article-content-container a.zippy"):
            box = heading.next
            while box is not None and box.tag != "div":
                box = box.next
            sections.setdefault(_text(heading), _text(box) if box is not None else "")
        if not sections:
            raise ParseError("Öğrenci teklifi yazısı okunamadı (sayfa yapısı değişmiş olabilir).")

        def section(*words: str, without: str | None = None) -> str | None:
            return next((t for h, t in sections.items()
                         if all(w in h for w in words) and (without is None or without not in h)), None)

        countries = section("YouTube Premium", "desteklendiği ülkeler") or ""
        pro = section("Google AI Pro", "indirimli", without="YouTube")
        bundle = section("Google AI Pro", "YouTube Premium Öğrenci", "paketi")
        self.offer_seen("pro-student", _offer_problem(pro))
        self.offer_seen("pro-youtube-student", _offer_problem(bundle) or (
            "" if "Türkiye" in countries else "Google'ın ülke listesinde Türkiye görünmüyor."))
        return []


def _offer_problem(text: str | None) -> str:
    if text is None:
        return "Google'ın öğrenci sayfasında bu paket artık görünmüyor."
    if _OFFER_TIME not in text:
        return f'Google\'ın öğrenci sayfasında "{_OFFER_TIME}" yazısı artık yok.'
    if any("Türkiye" in excluded for excluded in _EXCLUDED.findall(text)):
        return "Google, Türkiye'yi bu teklifin dışında bırakmış."
    if price := _TL.search(text):
        return f"Google'ın öğrenci sayfasında artık fiyat yazıyor: {price[0]}"
    return ""
