"""S Sport Plus — resmi paket sayfası (ssportplus.com/hemen-uye-ol/).

Sayfa sunucuda üretilir (WordPress). Her paket bir "paket-block_…" kutusudur:
  "AYLIK PAKET"  → "399 ₺ / AYLIK"                         → Aylık paket (aylık)
  "YILLIK PAKET" → "233.25 ₺ / AYLIK" + "Yıllık Tek Çekim 2.799TL’dir." → Yıllık paket (yıllık)
Yıllık fiyat "Yıllık Tek Çekim" cümlesinden alınır ve kutudaki aylık karşılığın 12 katıyla
(kuruş farkına kadar) aynı olmalı. Kutuda "Taahhüt Yok" yazmalı (taahhütsüz web fiyatı).

Okunmayan (tahmin edilmez): indirim/kampanya/yüzde ifadesi, kalıba uymayan veya birden fazla
fiyat, aynı başlıklı birden fazla kutu.
"""

import re
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

_AMOUNT = r"\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})?"
_PER_MONTH = re.compile(rf"^({_AMOUNT}) ₺ / AYLIK$")
_YEARLY = re.compile(r"Yıllık Tek Çekim (\d{1,3}(?:\.\d{3})*)\s*TL")
_CAMPAIGN = re.compile(r"indirim|kampanya|%|ilk \d+ ay", re.I)


def _text(node) -> str:
    return " ".join(node.text().replace("\xa0", " ").split())


class SSportPlusFetcher(Fetcher):
    service_slug = "s-sport-plus"
    url = "https://www.ssportplus.com/hemen-uye-ol/"
    plans = (
        PlanSpec(key="aylik", name="Aylık", period=Period.MONTHLY),
        PlanSpec(key="yillik", name="Yıllık", period=Period.YEARLY),
    )

    def _boxes(self, tree) -> dict[str, list]:
        boxes: dict[str, list] = {}
        for box in tree.css('div[id^="paket-block_"]'):
            title = next((_text(p) for p in box.css("p") if _text(p).endswith("PAKET")), None)
            if title:
                boxes.setdefault(title, []).append(box)
        return boxes

    def _per_month(self, box) -> Decimal | None:
        prices = [t for d in box.css("div") if (t := _text(d)).endswith("/ AYLIK") and "₺" in t and len(t) < 40]
        matches = {m[1] for t in prices if (m := _PER_MONTH.match(t))}
        return parse_tr_amount(matches.pop()) if len(matches) == 1 else None

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        boxes = self._boxes(tree)
        if not boxes:
            raise ParseError("Paket kutuları (paket-block_) bulunamadı (sayfa yapısı değişmiş olabilir).")

        results = []
        for title, key in (("AYLIK PAKET", "aylik"), ("YILLIK PAKET", "yillik")):
            found = boxes.get(title, [])
            if len(found) > 1:
                self.skip(key, f'"{title}" birden fazla kutuda; hangisi doğru bilinmez.')
            if len(found) != 1:
                continue
            box_text = _text(found[0])
            if _CAMPAIGN.search(box_text):
                self.skip(key, "Pakette kampanya/indirim var; kalıcı fiyat okunmadı.")
                continue
            if "Taahhüt Yok" not in box_text:
                continue
            per_month = self._per_month(found[0])
            if per_month is None:
                continue
            if key == "aylik":
                amount, period, raw = per_month, Period.MONTHLY, f"{title}: {per_month} ₺ / AYLIK, Taahhüt Yok"
            else:
                yearly = _YEARLY.findall(box_text)
                if len(yearly) != 1:
                    continue
                amount = parse_tr_amount(yearly[0])
                if abs(per_month * 12 - amount) > Decimal("0.12"):
                    self.skip(key, f"Yıllık tek çekim ({amount}) aylık karşılığın 12 katıyla ({per_month * 12}) uyuşmuyor.")
                    continue
                period, raw = Period.YEARLY, f"{title}: Yıllık Tek Çekim {yearly[0]}TL ({per_month} ₺ / AYLIK)"
            results.append(
                FetchResult(
                    plan_key=key,
                    amount=amount.quantize(Decimal("0.01")),
                    currency=Currency.TRY,
                    period=period,
                    raw_snippet=snippet(raw),
                    page_url=url,
                )
            )
        return results
