"""MUBI — resmi Türkiye üyelik sayfası (mubi.com/tr/tr/memberships).

Öncelik yapılandırılmış veridir: sayfanın sunucuda üretilen __NEXT_DATA__ JSON'unda
props.initialState.user.subscriptionPlans her planı açıkça verir:
  "month"         → Standart aylık   (price_in_cents, price_currency "TRY", renewal_period "month")
  "year"          → Standart yıllık  (renewal_period "year", tek ödeme)
  "month_student" → Öğrenci aylık
Sitedeki adı "MUBI Classic" olan paket veritabanında "Standart"tır.

Ek doğrulama: görünen "MUBI Classic" tablosundaki "₺229/ay" yapılandırılmış aylık fiyatla aynı
olmalı; değilse hiçbir fiyat okunmaz. Para birimi TRY olmayan, dönemi uymayan, MUBI GO içeren
veya metin fiyatı kuruş tutarıyla çelişen plan okunmaz (tahmin edilmez).
"""

import json
import re
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import Fetcher, FetchResult, ParseError, PlanSpec, parse_tr_amount, snippet
from app.models.enums import Currency, Period

TITLE = "MUBI Classic"
# subscriptionPlans anahtarı → (plan_key, paket adı, dönem, beklenen renewal_period)
PLANS = {
    "month": ("standart", "Standart", Period.MONTHLY, "month"),
    "year": ("standart-yillik", "Standart", Period.YEARLY, "year"),
    "month_student": ("ogrenci", "Öğrenci", Period.MONTHLY, "month"),
}
_MONTHLY = re.compile(r"₺\s?(\d{1,3}(?:\.\d{3})*(?:,\d{2})?)\s*/\s*ay\b")


def _text(node) -> str:
    return " ".join(node.text().replace("\xa0", " ").split())


def _visible_monthly(tree) -> Decimal:
    """Görünen "MUBI Classic" tablosundaki "/ay" etiketli tek aylık fiyat."""
    tables = [t for t in tree.css("table") if (th := t.css_first("thead th:last-child")) and _text(th) == TITLE]
    if len(tables) != 1:
        raise ParseError(f'"{TITLE}" tablosu {len(tables)} kez bulundu; tam olarak 1 bekleniyordu.')
    rows = [r for r in tables[0].css("tbody tr") if (td := r.css_first("td")) and _text(td).startswith("Aylık ücret")]
    if len(rows) != 1:
        raise ParseError('"Aylık ücret" satırı bulunamadı (sayfa yapısı değişmiş olabilir).')
    monthly = _MONTHLY.findall(_text(rows[0].css("td")[-1]))
    if len(monthly) != 1:
        raise ParseError(f"Görünen aylık fiyat tek ve '/ay' etiketli değil: {monthly!r}")
    return parse_tr_amount(monthly[0])


def _subscription_plans(tree) -> dict:
    scripts = tree.css('script#__NEXT_DATA__[type="application/json"]')
    if len(scripts) != 1:
        raise ParseError("Sayfada yapılandırılmış plan verisi (__NEXT_DATA__) yok.")
    try:
        plans = json.loads(scripts[0].text())["props"]["initialState"]["user"]["subscriptionPlans"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ParseError(f"Yapılandırılmış plan verisi okunamadı: {exc!r}") from exc
    if not isinstance(plans, dict) or not plans:
        raise ParseError("Yapılandırılmış plan verisi boş.")
    return plans


class MubiFetcher(Fetcher):
    service_slug = "mubi"
    url = "https://mubi.com/tr/tr/memberships"
    plans = tuple(PlanSpec(key=key, name=name, period=period) for key, name, period, _ in PLANS.values())

    def parse(self, html: str, url: str) -> list[FetchResult]:
        tree = LexborHTMLParser(html)
        data = _subscription_plans(tree)
        visible = _visible_monthly(tree)

        results = []
        for data_key, (key, name, period, renewal) in PLANS.items():
            plan = data.get(data_key)
            if not isinstance(plan, dict):
                continue
            cents, text = plan.get("price_in_cents"), str(plan.get("price", ""))
            if (
                plan.get("price_currency") != "TRY"
                or plan.get("renewal_period") != renewal
                or plan.get("includes_mubi_go") is not False
                or not isinstance(cents, int)
                or not text.startswith("₺")
            ):
                continue
            amount = Decimal(cents) / 100
            if parse_tr_amount(text) != amount:
                continue  # metin fiyatı ile kuruş tutarı çelişiyor
            results.append(
                FetchResult(
                    plan_key=key,
                    amount=amount.quantize(Decimal("0.01")),
                    currency=Currency.TRY,
                    period=period,
                    raw_snippet=snippet(f'subscriptionPlans.{data_key}: {text} ({plan.get("display_name")}, TRY)'),
                    page_url=url,
                )
            )

        standard = next((r for r in results if r.plan_key == "standart"), None)
        if standard is None or standard.amount != visible:
            raise ParseError(f"Yapılandırılmış aylık fiyat görünen fiyatla ({visible}) uyuşmuyor; okunmadı.")
        return results
