"""Apple Music — Apple'ın resmi Türkiye sayfası (apple.com/tr/apple-music/).

"Size en uygun aboneliği seçin" bölümünde (section#plans) her paket bir karttır:
li#individual / #student / #family, başlığı "Ayda sadece 89,99 TL. Yeni aboneler için ilk ay
teklifi ile." "İlk ay teklifi" ücretsiz ilk aydır; yazan tutar kalıcı aylık ücrettir. Bu, kartın kendi
dipnotuyla (#footnote-N: "... sonra aylık 89,99 TL abonelik ücreti alınır") ayrıca doğrulanır:
dipnotta tek bir aylık tutar olmalı ve başlıktakiyle aynı olmalı.

Okunmayanlar (tahmin edilmez):
- Kalıba uymayan veya birden fazla tutar içeren başlık; "ilk 3 ay", indirim, yüzde gibi kampanya
- Sayfadaki iCloud+ abonelerine özel indirimli fiyatlar (79,99 / 134,99 TL) — paket kartında değiller
"""

import re

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

# Kart kimliği → (plan_key, veritabanındaki paket adı)
CARDS = {"individual": ("bireysel", "Bireysel"), "student": ("ogrenci", "Öğrenci"), "family": ("aile", "Aile")}
_AMOUNT = r"(\d{1,3}(?:\.\d{3})*,\d{2})\s*TL"
_HEADLINE = re.compile(rf"^Ayda sadece {_AMOUNT}\b")
_CAMPAIGN = re.compile(r"ilk \d+ ay|\d+ ay (boyunca|süreyle)|indirim|%", re.I)
_MONTHLY = re.compile(rf"aylık {_AMOUNT}")


def _text(node) -> str:
    return " ".join(node.text().replace("\xa0", " ").split())


def _headline_text(node) -> str:
    """Başlık metni, dipnot işaretleri (*, 3, 4) olmadan."""
    parts = [n.text() for n in node.iter(include_text=True) if n.tag == "-text"]
    return " ".join("".join(parts).replace("\xa0", " ").split())


def _footnote_amounts(tree, headline) -> list[str] | None:
    link = headline.css_first('a[href^="#footnote-"]')
    if link is None:
        return None
    notes = tree.css(f'[id="{link.attributes["href"][1:]}"]')
    return _MONTHLY.findall(_text(notes[0])) if len(notes) == 1 else None


class AppleMusicFetcher(Fetcher):
    service_slug = "apple-music"
    url = "https://www.apple.com/tr/apple-music/"
    plans = tuple(PlanSpec(key=key, name=name, period=Period.MONTHLY) for key, name in CARDS.values())

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        section = tree.css_first("section#plans")
        if section is None:
            raise ParseError("Paketler bölümü (section#plans) bulunamadı.")

        results = []
        for card_id, (key, name) in CARDS.items():
            cards = section.css(f"li#{card_id}")
            if len(cards) != 1:
                continue
            title = cards[0].css_first("h3")
            headline = cards[0].css_first("p.tile-headline")
            if title is None or headline is None or _text(title) != name:
                continue
            text = _headline_text(headline)
            match = _HEADLINE.match(text)
            if not match or len(re.findall(_AMOUNT, text)) != 1 or _CAMPAIGN.search(text):
                continue
            # Kartın dipnotundaki kalıcı aylık ücret başlıktakiyle aynı olmalı
            if _footnote_amounts(tree, headline) != [match[1]]:
                continue
            results.append(
                FetchResult(
                    plan_key=key,
                    amount=parse_tr_amount(match[1]),
                    currency=Currency.TRY,
                    period=Period.MONTHLY,
                    raw_snippet=snippet(f"{name}: {text}"),
                    page_url=url,
                )
            )
        return results
