"""YouTube Premium — youtube.com/premium (Türkiye, Türkçe).

Paketler sayfanın kendi verisinde (ytInitialData) "optionSectionRenderer" bölümleriyle gelir: bölüm
başlığı "Premium Lite" / "Premium", içinde paket adı ve "İlk ay ₺0 • Ardından ₺119,99/ay" metni.
Deneme ayı (₺0) değil, sonrasındaki düzenli aylık tutar okunur. Yıllık paket "12 ay boyunca ₺1.199,99".
YouTube aynı adreste iki ayrı sayfa düzeni gönderebiliyor (22.12.2026); ikisi de okunur.
Aynı bölüm sayfada birkaç kez geçer; hepsi aynı fiyatı vermeli (ortak doğrulama farklıysa reddeder).
"""

import json
import re
from collections.abc import Iterator

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_DATA = re.compile(r"^\s*var ytInitialData = (\{.*\});\s*$", re.S)
_AMOUNT = r"₺(\d{1,3}(?:\.\d{3})*,\d{2})"
_MONTHLY = re.compile(rf"(?:^|Ardından ){_AMOUNT}/ay$")
_YEARLY = re.compile(rf"^12 ay boyunca {_AMOUNT}$")
_KEYS = {
    ("Premium Lite", "Bireysel"): "lite",
    ("Premium", "Bireysel"): "individual",
    ("Premium", "Aile planı"): "family",
    ("Premium", "Öğrenci"): "student",
    ("Premium", "Yıllık"): "individual-yearly",
    # Sayfanın ikinci düzeni: bölümler döneme göre ayrılır, Premium Lite bu düzende hiç geçmez
    ("Aylık planlar", "Bireysel"): "individual",
    ("Aylık planlar", "Aile"): "family",
    ("Aylık planlar", "Öğrenci"): "student",
    ("Yıllık planlar", "1 yıllık bireysel"): "individual-yearly",
}


def _text(node: object) -> str:
    """{"runs": [{"text": ...}]} → düz metin; görünmez birleştirme karakterleri (U+2060, U+200B) atılır."""
    if isinstance(node, str):
        return node.strip()
    runs = node.get("runs", []) if isinstance(node, dict) else []
    return " ".join(re.sub("[\u2060\u200b]", "", "".join(r.get("text", "") for r in runs)).split())


def _find(node: object, key: str) -> Iterator[dict]:
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key and isinstance(value, dict):
                yield value
            yield from _find(value, key)
    elif isinstance(node, list):
        for value in node:
            yield from _find(value, key)


class YouTubePremiumFetcher(Fetcher):
    service_slug = "youtube-premium"
    url = "https://www.youtube.com/premium?hl=tr&gl=TR"
    plans = (
        PlanSpec(key="lite", name="Premium Lite", period=Period.MONTHLY),
        PlanSpec(key="individual", name="Bireysel", period=Period.MONTHLY),
        PlanSpec(key="family", name="Aile", period=Period.MONTHLY),
        PlanSpec(key="student", name="Öğrenci", period=Period.MONTHLY),
        PlanSpec(key="individual-yearly", name="Bireysel", period=Period.YEARLY),
    )

    def parse(self, html: str, url: str) -> list[FetchResult]:
        found = [m[1] for s in LexborHTMLParser(html).css("script") if (m := _DATA.match(s.text() or ""))]
        if len(found) != 1:
            raise ParseError(f"YouTube sayfa verisi {len(found)} kez bulundu; tam olarak 1 bekleniyordu.")
        try:
            data = json.loads(found[0])
        except json.JSONDecodeError as exc:
            raise ParseError(f"YouTube sayfa verisi okunamadı: {exc}") from exc

        results, titles = [], set()
        for section in _find(data, "optionSectionRenderer"):
            title = _text(section.get("title"))
            titles.add(title)
            for item in _find(section.get("optionItems"), "optionItemRenderer"):
                key = _KEYS.get((title, _text(item.get("title"))))
                if key is None:
                    continue
                price = _text(item.get("subtitle"))
                period = self.spec(key).period
                match = (_MONTHLY if period == Period.MONTHLY else _YEARLY).search(price)
                if match:
                    results.append(FetchResult(key, parse_tr_amount(match[1]), Currency.TRY, period,
                                               snippet(f"{title} — {_text(item.get('title'))}: {price}"), url))
        if not results:
            raise ParseError("YouTube sayfasında TL fiyatlı paket bulunamadı.")
        if "Aylık planlar" in titles and "Premium Lite" not in titles:
            self.skip("lite", "YouTube bu açılışta Premium Lite'ı göstermeyen sayfa düzenini gönderdi.")
        return results
