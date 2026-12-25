"""Resmi sayfaların eski düzenleri (sadece arşiv kopyaları için; bugünkü okuyucular bunları kullanmaz).

Her fonksiyon sayfa metninden {paket anahtarı: tutar} döndürür. Bölüm tam olarak bir kez bulunmalı, içindeki
bütün satırlar kalıba uymalıdır; aksi halde boş döner.
"""

import json
import re
from decimal import Decimal
from html import escape

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.adobe_cc import OFFERS as ADOBE_OFFERS
from app.fetchers.app_store import in_app_purchases
from app.fetchers.base import ParseError, parse_tr_amount
from app.fetchers.mubi import PLANS as MUBI_PLANS

# Aynı resmi sayfanın başka veya eski adresleri
OLD_URLS = {
    "netflix": ("https://help.netflix.com/tr/node/24926/tr", "https://help.netflix.com/en/node/24926/tr"),
    "icloud-plus": ("https://support.apple.com/tr-tr/HT201238",),
}


def page_text(html: str) -> str:
    tree = LexborHTMLParser(html)
    for node in tree.css("script, style"):
        node.decompose()
    return " ".join(tree.body.text(separator=" ").split()) if tree.body else ""


_EXTRA = r"(?:Add (?:1 extra member|up to 2 extra members) for \d+\.\d\d(?: each)? ?/ ?month )?"  # ek üye ücreti okunmaz
_NETFLIX = (
    r"Ücretler \(Türk Lirası\) Temel plan ?: ?Ayda ([\d.,]+) TL Standart plan ?: ?Ayda ([\d.,]+) TL Premium plan ?: ?Ayda ([\d.,]+) TL",
    # 2023: en üst paketin Türkçe adı "Özel"di (İngilizce sayfada Premium)
    r"Ücretler \(Türk Lirası\) Temel Plan ?: ?Aylık ([\d.,]+) TL Standart Plan ?: ?Aylık ([\d.,]+) TL Özel Plan ?: ?Aylık ([\d.,]+) TL",
    rf"Pricing \(Turkish Lira\) Basic ?: ?(\d+\.\d\d) (?:TRY|TL) ?/ ?month Standard ?: ?(\d+\.\d\d) (?:TRY|TL) ?/ ?month {_EXTRA}"
    r"Premium ?: ?(\d+\.\d\d) (?:TRY|TL) ?/ ?month",
)


def _netflix(text: str) -> dict[str, str]:
    rows = [row for pattern in _NETFLIX for row in re.findall(pattern, text)]
    if len(rows) != 1:
        return {}
    return {key: v if re.fullmatch(r"\d+\.\d\d", v) else str(parse_tr_amount(v)) for key, v in zip(("temel", "standart", "premium"), rows[0])}


def _icloud(text: str) -> dict[str, str]:
    amount = r"([\d.]+,\d\d) ?TL"
    sizes = ("50", "200", "2", "6", "12")
    units = ("GB", "GB", "TB", "TB", "TB")
    rows = " ".join(rf"{s} ?{u} ?: ?{amount}" for s, u in zip(sizes, units))
    found = re.findall(rf"Türkiye(?: ?[\d,]+)? \((?:TRY|TL)\) {rows}", text)
    if len(found) != 1:  # 2023'te sadece ilk üç boyut vardı
        found = re.findall(rf"Türkiye(?: ?[\d,]+)? \((?:TRY|TL)\) {rows.split(' 6 ?TB')[0]}(?! \d+ ?TB)", text)
    if len(found) != 1:
        return {}
    return {f"{s}{u.lower()}": str(parse_tr_amount(v)) for s, u, v in zip(sizes, units, found[0])}


def _amazon(text: str) -> dict[str, str]:
    found = set(re.findall(r"İlk (?:\d+ günler|\d+ ay) sonrasında Prime (\d+,\d\d) ?₺/ay\.", text))
    found |= set(re.findall(r"sona erdiğinde, Amazon Prime aylık sadece ₺(\d+,\d\d)\.", text))  # 2024 – 2025 başı
    return {"prime": str(parse_tr_amount(found.pop()))} if len(found) == 1 else {}


_TL = r"(\d+,\d\d) TL"
_APPLE_MUSIC_TABLE = re.compile(rf"Öğrenci \d? ?{_TL}/ay .{{0,40}}?Bireysel {_TL}/ay .{{0,40}}?Aile \d? ?{_TL}/ay")
_APPLE_MUSIC_NOTES = {  # sayfa altındaki "Kimler abone olabilir" cümleleri
    "ogrenci": re.compile(rf"Öğrenciler ayda {_TL}.ye Apple Music Öğrenci Üyeliği"),
    "bireysel": re.compile(rf"Bireysel aboneler (?:ücretsiz deneme süresi bittikten sonra )?aylık {_TL}"),
    "aile": re.compile(rf"Aile Üyeliği ise ayda yalnızca {_TL}.ye"),
}


def _apple_music(text: str) -> dict[str, str]:
    found = {key: set(pattern.findall(text)) for key, pattern in _APPLE_MUSIC_NOTES.items()}
    for row in _APPLE_MUSIC_TABLE.findall(text):
        for key, amount in zip(_APPLE_MUSIC_NOTES, row):
            found[key].add(amount)
    return {key: str(parse_tr_amount(amounts.pop())) for key, amounts in found.items() if len(amounts) == 1}


def _hbo_max(text: str) -> dict[str, str]:
    """2026'nın ilk yarısı: "229,90 TL /ay ... Veya yılda 2.299 TL /yıl ödeyin". Kampanyalı sayfa okunmaz."""
    if "FIRSATI" in text:
        return {}
    prices = {}
    for key, title in (("standart", "Standart Aynı anda iki cihazda"), ("ozel", "Özel Dört cihazda")):
        rows = set(re.findall(rf"{title} izleme (?:(?!PAKETİNİZİ).){{0,300}}? (\d+,\d\d) TL /ay PAKETİNİZİ SEÇİN Veya yılda (\d\.\d{{3}}) TL /yıl", text))
        if len(rows) == 1:
            monthly, yearly = rows.pop()
            prices |= {key: str(parse_tr_amount(monthly)), f"{key}-yearly": str(parse_tr_amount(f"{yearly},00"))}
    return prices


def _xbox(text: str) -> dict[str, str]:
    """2023-2025: "Uygun olan tarifeyi seçin" bölümündeki PC Game Pass kartı (deneme ayı fiyatı ayrıca yazar, okunmaz)."""
    found = set(re.findall(r"(?:ŞİMDİ KATIL|tarifeyi seçin) PC Game Pass (\d+,\d\d) ?₺/ay", text))
    return {"pc": str(parse_tr_amount(found.pop()))} if len(found) == 1 else {}


def _storytel(text: str) -> dict[str, str]:
    """Tek hesaplık "Sınırsız" kartı. Üstteki "ilk 2 ay" kampanya fiyatı okunmaz."""
    found = set(re.findall(r"Sınırsız Sınırsızca dinlemek ve okumak isteyenler için\. ₺(\d+)\.(\d\d) /ay (?:İLK AY ₺[\d.,]+ )?1 hesap", text))
    return {"bireysel": ".".join(found.pop())} if len(found) == 1 else {}


def _apple_arcade(text: str) -> dict[str, str]:
    found = set(re.findall(r"(?:Apple Arcade aboneliği ayda|deneme süresi bittikten sonra aylık) (\d+,\d\d) TL", text))
    return {"bireysel": str(parse_tr_amount(found.pop()))} if len(found) == 1 else {}


def _s_sport_plus(text: str) -> dict[str, str]:
    """Yıllık: "Yıllık Tek Çekim 1.299TL’dir". Sayfadaki aylık karşılığının ("108.25 ₺ / AYLIK") 12 katı olmalı."""
    found = {_loose_amount(a) for a in re.findall(r"Yıllık Tek Çekim (\d[\d.,]*\d) ?TL.dir", text)}
    monthly = [_loose_amount(a) for a in re.findall(r"(\d[\d.,]*\d) ?₺ / AYLIK", text)]
    if len(found) != 1 or not any(abs(m * 12 - next(iter(found))) <= 1 for m in monthly):
        return {}
    return {"yillik": f"{found.pop():.2f}"}


def _loose_amount(text: str) -> Decimal:
    """Bu sayfa kuruşu da noktayla yazar: "1.299" bin iki yüz doksan dokuz, "82.41" seksen iki lira."""
    return Decimal(re.sub(r"\.(?=\d{3}\b)", "", text).replace(",", "."))


def _mubi(html: str) -> dict[str, str]:
    """2025: paketin görünen adı "MUBI"ydi; sayfa verisindeki plan anahtarları bugünküyle aynı."""
    node = LexborHTMLParser(html).css_first("#__NEXT_DATA__")
    try:
        plans = json.loads(node.text())["props"]["initialState"]["user"]["subscriptionPlans"]
        rows = {key: plans[name] for name, (key, _, _, period) in MUBI_PLANS.items()
                if name in plans and plans[name]["renewal_period"] == period and not plans[name]["includes_mubi_go"]}
        prices = {key: re.fullmatch(r"₺(\d{1,3}(?:\.\d{3})*)", row["price"]) for key, row in rows.items()}
    except (AttributeError, KeyError, TypeError, ValueError):
        return {}
    if not prices or not all(prices.values()) or f"{prices['standart'][0] if 'standart' in prices else '-'} /ay" not in page_text(html):
        return {}  # TL değil ya da görünen aylık fiyatla aynı değil
    return {key: str(parse_tr_amount(f"{match[1]},00")) for key, match in prices.items()}


def _chatgpt(html: str) -> dict[str, str]:
    """App Store'da "ChatGPT Plus" aylık fiyatı; bazı kopyalarda aynı adla çok daha yüksek ikinci bir tutar da var.

    OpenAI Plus'ı yıllık veya çok aylık satmaz (help.openai.com/en/articles/6950777, 5 Haziran 2026 kopyası:
    "we do not support annual billing"), bu yüzden Go'dan pahalı olan küçük tutar aylık ücrettir.
    """
    try:
        found = in_app_purchases(html, "https://apps.apple.com/tr/app/chatgpt/id6448311069")
        plus, go = ([parse_tr_amount(p.removeprefix("₺")) for p in found.get(name, ())] for name in ("ChatGPT Plus", "ChatGPT Go"))
    except ParseError:
        return {}
    if not plus or len(plus) > 2 or max(go, default=Decimal(0)) >= min(plus) or (len(plus) == 2 and max(plus) < min(plus) * 8):
        return {}
    return {"plus": str(min(plus))}


def _adobe(text: str) -> dict[str, str]:
    """Adobe fiyat verisinin 2025-2026 biçimi: para birimi "analytics" alanında. Teklif numarası bugünküyle aynı olmalı."""
    try:
        [offer] = json.loads(text, parse_float=Decimal)["resolvedOffers"]
        details, analytics = offer["priceDetails"], json.loads(offer["analytics"])
        key = next(k for k, (_, offer_id) in ADOBE_OFFERS.items() if offer_id in offer["offerSelectorIds"])
        regular = (analytics["currencyCode"] == "TRY" and offer["term"] == "MONTHLY" and offer["commitment"] == "YEAR"
                   and offer["offerType"] == "BASE" and details["taxDisplay"].startswith("TAX_INCLUSIVE")
                   and details.get("priceWithoutDiscount", details["price"]) == details["price"])
    except (KeyError, TypeError, ValueError, AttributeError, StopIteration):
        return {}
    return {key: f"{details['price']:.2f}"} if regular else {}


_HTML_LAYOUTS = {"adobe-cc": _adobe, "mubi": _mubi, "chatgpt": _chatgpt}  # görünen metne değil sayfa verisine bakanlar
_LAYOUTS = {"netflix": _netflix, "icloud-plus": _icloud, "amazon-prime": _amazon, "apple-music": _apple_music, "hbo-max": _hbo_max, "s-sport-plus": _s_sport_plus, "xbox-game-pass": _xbox,
            "storytel": _storytel, "apple-arcade": _apple_arcade}


_APP_STORE_TERM = ("In-App Purchases", "Uygulama İçi Satın Almalar")
# Adı sonradan değişen ürünler: Max 20x, 30 Ekim 2026'da Ultra oldu; Max, Pro'nun 5 katıdır (claude.com/changelog)
_RENAMED = {"Claude Max 5x - Monthly": "Claude Max - Monthly", "Claude Max 20x - Monthly": "Claude Ultra - Monthly"}


def modern_app_store(html: str) -> str | None:
    """App Store'un eski sayfasındaki satın alma listesini bugünkü düzende yeniden yazar; liste yoksa None."""
    terms = [dt for dt in LexborHTMLParser(html).css("dt") if " ".join(dt.text().split()) in _APP_STORE_TERM]
    if len(terms) != 1:
        return None
    section = terms[0].next
    while section is not None and section.tag not in ("dd", "details"):
        section = section.next
    if section is None:
        return None
    rows = []
    for item in section.css("li"):
        # Başlık iç içe iki span olabilir: aynı metin bir kez sayılır
        texts = list(dict.fromkeys(" ".join(s.text().replace("\xa0", " ").split()) for s in item.css("span")))
        if len(texts) == 2:
            rows.append((_RENAMED.get(texts[0], texts[0]), texts[1]))
    if not rows:
        return None
    items = "".join(f"<li><span>{escape(name)}</span><span>{escape(price)}</span></li>" for name, price in rows)
    return f"<dl><dt>{_APP_STORE_TERM[0]}</dt><dd><ul>{items}</ul></dd></dl>"


def read_old(slug: str, html: str) -> dict[str, str]:
    layout = _LAYOUTS.get(slug)
    prices = layout(page_text(html)) if layout else _HTML_LAYOUTS[slug](html) if slug in _HTML_LAYOUTS else {}
    if not prices:
        raise ParseError("Eski sayfa düzeni de okunamadı.")
    return prices
