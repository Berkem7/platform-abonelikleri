"""App Store Türkiye sayfası (apps.apple.com/tr/app/...) için ortak okuma.

Sayfanın "In-App Purchases" / "Uygulama İçi Satın Almalar" bölümünde her satır bir ürün adı ve
TL fiyatıdır ("Claude Pro - Monthly" / "₺999,99"). App Store bu listede dönem bilgisi vermez;
bu yüzden sadece adında dönemi açıkça yazan ürünler okunur (okuyucu eşlemesinde belirtilir) ve
ürün listede tek bir fiyatla geçmelidir. Aynı ad farklı fiyatlarla geçiyorsa okunmaz.

Liste en fazla 10 üründür ve her açılışta başka 10 ürün gelebilir. Apple her sayfayı 15 dakika hafızasında tutar
(Cache-Control: max-age=900), yani eksik liste birkaç dakika sonra yine aynı gelir. Aynı sayfanın Türkçe görünümü
(?l=tr) ayrı tutulur ve listesi farklı olabilir: ana sayfada çıkmayan paket için ona da bir kez bakılır.
"""

import re
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal
from typing import Literal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, NotListedError, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Channel, Currency

HEADINGS = ("In-App Purchases", "Uygulama İçi Satın Almalar", "Uygulama İçi Satın Alımlar")
TURKISH_VIEW = "?l=tr"
CACHE_TIME = timedelta(minutes=15)  # Apple'ın sayfayı hafızasında tuttuğu süre; bundan önce yeniden bakmak işe yaramaz
# App Store en fazla bu kadar satır gösterir; daha çok ürünü olan uygulamada her açılışta başkaları çıkabilir
FULL_LIST = 10
# checks.py bu sebeple okunmayan paketi 7 gün boyunca hiç görünmezse bildirir
NOT_LISTED = "App Store bu açılışta paketi listelemedi (listesi değişken)."


def _text(node) -> str:
    return " ".join(node.text().replace("\xa0", " ").split())


def _rows(html: str, url: str) -> list[tuple[str, str]]:
    """Listedeki satırlar: (ürün adı, "₺999,99"). Bölüm yoksa ParseError."""
    if "apps.apple.com/tr/" not in url:
        raise ParseError(f"App Store Türkiye sayfası değil: {url}")
    tree = LexborHTMLParser(html)
    headings = [dt for dt in tree.css("dt") if _text(dt) in HEADINGS]
    if len(headings) != 1:
        raise ParseError(f"Uygulama içi satın almalar bölümü {len(headings)} kez bulundu; tam olarak 1 bekleniyordu.")
    section = headings[0].next
    while section is not None and section.tag != "dd":
        section = section.next
    if section is None:
        raise ParseError("Uygulama içi satın almalar listesi yok.")

    rows = []
    for item in section.css("li"):
        spans = [_text(s) for s in item.css("span")]
        if len(spans) == 2 and spans[1].startswith("₺"):
            rows.append((spans[0], spans[1]))
    if not rows:
        raise ParseError("Uygulama içi satın almalar listesinde TL fiyatlı ürün yok.")
    return rows


def in_app_purchases(html: str, url: str) -> dict[str, set[str]]:
    """Ürün adı → listede geçtiği fiyat metinleri ("₺999,99"). Bölüm yoksa ParseError."""
    purchases: dict[str, set[str]] = {}
    for name, price in _rows(html, url):
        purchases.setdefault(name, set()).add(price)
    return purchases


_TRY = re.compile(r"^₺(\d{1,3}(?:\.\d{3})*,\d{2})$")
# Aynı ürün adı aylık ve yıllık fiyatla iki kez geçiyorsa yıllık, aylığın yaklaşık 10 katıdır
YEARLY_RATIO = (Decimal(8), Decimal(12))


@dataclass(frozen=True)
class Product:
    """App Store ürün adı → paket. pick: "only" tek fiyat; "monthly"/"yearly" aynı adın iki fiyatından biri.

    "current": aynı adlı ve aynı dönemli iki fiyattan yükseği. App Store eski abonelerin düşük fiyatını da
    listede tutar. Sadece güncel fiyatın yüksek olan olduğu servisin kendi sayfasından doğrulanmışsa kullanılır.
    """

    name: str
    pick: Literal["only", "monthly", "yearly", "current"] = "only"
    ratio: tuple[Decimal, Decimal] = YEARLY_RATIO  # farklıysa servisin resmi yıllık indirim oranına dayanır


class AppStorePage(Fetcher):
    """Ana sayfası App Store Türkiye olan okuyucu. Listede çıkmayan paket için Türkçe görünüme de bakar."""

    # Türkçe sayfadaki ürün adı → İngilizce sayfadaki ad. Sadece iki sayfada da görülüp doğrulanan adlar yazılır;
    # burada olmayan ad iki sayfada aynıdır veya bilinmiyordur, tahmin edilmez.
    turkish_names: dict[str, str] = {}

    def read(self, purchases: dict[str, set[str]], url: str, full: bool) -> list[FetchResult]:
        """Ürün listesinden paketleri okur. full: liste dolu, yani görünmeyen ürün bu seferlik çıkmamış olabilir."""
        raise NotImplementedError

    def parse(self, html: str, url: str) -> list[FetchResult]:
        return self.read(in_app_purchases(html, url), url, len(_rows(html, url)) >= FULL_LIST)

    def other_view(self, missing: list[PlanSpec]) -> str | None:
        if all(spec.channel != Channel.APP_STORE for spec in missing):
            return None
        return self.url.split("?")[0] + TURKISH_VIEW

    def parse_other_view(self, pages: list[tuple[str, str]], keys: set[str], strict: bool) -> list[FetchResult]:
        """Önce Türkçe sayfanın kendi listesi, yetmezse bütün sayfaların birleşimi okunur (aylık fiyat birinde, yıllık öbüründe
        olabilir). strict ise sadece birleşim: sayfalar farklı fiyat gösterdiyse paket yine okunmaz."""
        url, html = pages[-1]
        view: dict[str, set[str]] = {}
        for name, prices in in_app_purchases(html, url).items():
            view.setdefault(self.turkish_names.get(name, name), set()).update(prices)
        merged = {name: set(prices) for name, prices in view.items()}
        for page_url, page in pages[:-1]:
            if "apps.apple.com/tr/" not in page_url:
                continue
            try:
                listed = in_app_purchases(page, page_url)
            except ParseError:
                continue
            for name, prices in listed.items():
                merged.setdefault(name, set()).update(prices)

        found: dict[str, FetchResult] = {}
        for purchases in (merged,) if strict else (view, merged):
            for result in self.read(purchases, url, full=True):
                if result.plan_key in keys:
                    found.setdefault(result.plan_key, replace(result, raw_snippet=snippet(f"{result.raw_snippet} (Türkçe sayfa)")))
        return list(found.values())


class AppStoreFetcher(AppStorePage):
    """Fiyatı sadece App Store Türkiye sayfasından okunan servisler.

    Beklenen ürün yoksa veya fiyatı tek anlamlı değilse o paket okunmaz: kontrol "başarısız" olur ve
    admin'e haber gider. Liste doluysa ve ürünün adı hiç geçmiyorsa paket o seferlik atlanır (NOT_LISTED).
    İki fiyatlı ürün sadece büyük fiyat küçüğün 8–12 katıysa
    (veya ürün için yazılan orandaysa) ayrılır.
    """

    products: dict[str, Product]

    def read(self, purchases: dict[str, set[str]], url: str, full: bool) -> list[FetchResult]:
        results = []
        for key, product in self.products.items():
            if product.name not in purchases and full:
                self.skip(key, NOT_LISTED)
            texts = {parse_tr_amount(m[1]): t for t in purchases.get(product.name, ()) if (m := _TRY.match(t))}
            amount = self._pick(sorted(texts), product.pick, product.ratio)
            if amount is not None:
                results.append(FetchResult(key, amount, Currency.TRY, self.spec(key).period,
                                           snippet(f"App Store uygulama içi: {product.name} {texts[amount]}"), url))
        return results

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        results = super().parse_pages(pages)
        reasons = getattr(self, "skip_reasons", {})
        if not results and all(reasons.get(spec.key) == NOT_LISTED for spec in self.plans):
            raise NotListedError("App Store bu açılışta paketlerin hiçbirini listelemedi (listesi değişken).")
        return results

    @staticmethod
    def _pick(amounts: list[Decimal], pick: str, ratio: tuple[Decimal, Decimal]) -> Decimal | None:
        if pick == "only":
            return amounts[0] if len(amounts) == 1 else None
        if pick == "current":
            return amounts[1] if len(amounts) == 2 else None
        if len(amounts) != 2 or not ratio[0] <= amounts[1] / amounts[0] <= ratio[1]:
            return None
        return amounts[0] if pick == "monthly" else amounts[1]
