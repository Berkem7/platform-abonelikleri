"""Karşılaştırma (/karsilastir): en fazla 3 servis yan yana.

Her satırda en iyi (en düşük) değer vurgulanır. Kurallar:
- Sadece aynı para birimindeki ve aynı dönemdeki tutarlar birbiriyle karşılaştırılır (TL ile dolar, aylık ile yıllık değil).
  1 yıllık maliyet satırında dönem fark etmez: hepsi 1 yıla çevrilmiştir.
- Karşılaştırılabilir en az 2 değer yoksa vurgu yapılmaz.
- Eşitlikte eşit olanların hepsi vurgulanır. Değeri olmayan hücre vurgulanmaz.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from app.models import Plan, Service
from app.models.enums import Currency, Period
from app.services.pricing import PlanPrices, ServiceSummary, change_label

MAX_SERVICES = 3

# Karşılaştır sayfasındaki hazır seçenekler (sık karşılaştırılan servisler)
SUGGESTIONS = (
    ("netflix", "disney-plus", "hbo-max"),
    ("spotify", "youtube-premium", "apple-music"),
    ("chatgpt", "claude", "google-ai"),
    ("icloud-plus", "google-one", "dropbox"),
    ("ps-plus", "xbox-game-pass", "ea-play"),
    ("amazon-prime", "hepsiburada-premium"),
)


@dataclass
class ParsedSelection:
    slugs: list[str]
    unknown: list[str] = field(default_factory=list)
    truncated: bool = False


def parse_selection(raw_values: list[str], known_slugs: set[str]) -> ParsedSelection:
    """?s=a,b&s=c → ["a", "b", "c"]: tekrarlar atılır, bilinmeyenler ayrılır, en fazla 3."""
    seen: list[str] = []
    unknown: list[str] = []
    for raw in raw_values:
        for part in raw.split(","):
            slug = part.strip().lower()
            if not slug or slug in seen or slug in unknown:
                continue
            (seen if slug in known_slugs else unknown).append(slug)
    return ParsedSelection(seen[:MAX_SERVICES], unknown[:MAX_SERVICES], truncated=len(seen) > MAX_SERVICES)


@dataclass
class Cell:
    """Tablo hücresi. value: karşılaştırma için kullanılan sayı (tutar veya yüzde)."""

    value: Decimal | None = None
    currency: Currency | None = None  # yüzde satırında None
    plan: Plan | None = None
    period: Period | None = None
    detail_amount: Decimal | None = None  # ör. yıllık paketin aylık eşdeğeri
    on: str | None = None  # ör. zam tarihi
    empty_text: str = "—"
    highlight: bool = False
    bar: int | None = None  # çubuğun genişliği (yüzde): grubun en yüksek değerine göre


@dataclass
class Row:
    key: str
    label: str
    cells: list[Cell]


def _priced(plans: list[PlanPrices], period: Period | None = None) -> list[PlanPrices]:
    return [
        p for p in plans if p.current is not None and not p.is_addon and (period is None or p.plan.period == period)
    ]


def _cheapest(plans: list[PlanPrices]) -> PlanPrices | None:
    if not plans:
        return None
    return min(plans, key=lambda p: (p.current.currency != Currency.TRY, p.current.amount, p.plan.sort_order))


def _most_expensive(plans: list[PlanPrices]) -> PlanPrices | None:
    if not plans:
        return None
    return min(plans, key=lambda p: (p.current.currency != Currency.TRY, -p.current.amount, p.plan.sort_order))


def _price_cell(plan_prices: PlanPrices | None, empty_text: str = "—") -> Cell:
    if plan_prices is None:
        return Cell(empty_text=empty_text)
    current = plan_prices.current
    return Cell(
        value=current.amount,
        currency=current.currency,
        plan=plan_prices.plan,
        period=plan_prices.plan.period,
    )


def cheapest_cell(summary: ServiceSummary) -> Cell:
    return _price_cell(summary.headline)


def top_plan_cell(summary: ServiceSummary) -> Cell:
    """En üst paket: en pahalı aylık paket (TL öncelikli); aylık yoksa en pahalı yıllık."""
    plans = _priced(summary.plans, Period.MONTHLY) or _priced(summary.plans)
    return _price_cell(_most_expensive(plans))


def annual_cost_cell(summary: ServiceSummary) -> Cell:
    """En ucuz paketle 1 yıl: aylıksa 12 × aylık, yıllıksa yıllık fiyat."""
    headline = summary.headline
    if headline is None:
        return Cell()
    current = headline.current
    monthly = headline.plan.period == Period.MONTHLY
    return Cell(
        value=current.amount * 12 if monthly else current.amount,
        currency=current.currency,
        plan=headline.plan,
        period=headline.plan.period,
    )


def yearly_option_cell(summary: ServiceSummary) -> Cell:
    """En ucuz yıllık paket ve aylık eşdeğeri; yıllık paket yoksa "Yok"."""
    yearly = _cheapest(_priced(summary.plans, Period.YEARLY))
    if yearly is None:
        has_yearly_plan = any(p.plan.period == Period.YEARLY for p in summary.plans)
        # Yıllık paket var ama fiyatı doğrulanmamışsa "Yok" demek yanlış olur
        return Cell(empty_text="—" if has_yearly_plan else "Yok")
    cell = _price_cell(yearly)
    cell.detail_amount = (yearly.current.amount / 12).quantize(Decimal("0.01"))
    return cell


def last_increase_cell(summary: ServiceSummary) -> Cell:
    increase = summary.last_increase
    if increase is None:
        return Cell()
    return Cell(value=increase.pct, plan=increase.plan, on=change_label(increase.new))


def _highlight(cells: list[Cell], same_period: bool) -> None:
    groups: dict[tuple, list[Cell]] = {}
    for cell in cells:
        if cell.value is not None:
            groups.setdefault((cell.currency, cell.period if same_period else None), []).append(cell)
    for group in groups.values():
        if len(group) < 2:
            continue
        best, top = min(c.value for c in group), max(c.value for c in group)
        for cell in group:
            cell.highlight = cell.value == best
            cell.bar = max(3, round(cell.value / top * 100)) if top > 0 else None


ROW_BUILDERS = [
    ("cheapest", "En ucuz paket", cheapest_cell),
    ("top", "En üst paket", top_plan_cell),
    ("annual", "En ucuz paketle 1 yıllık maliyet", annual_cost_cell),
    ("yearly", "Yıllık ödeme seçeneği", yearly_option_cell),
    ("increase", "Son zam oranı", last_increase_cell),
]


def build_rows(summaries: list[ServiceSummary]) -> list[Row]:
    rows = []
    for key, label, builder in ROW_BUILDERS:
        cells = [builder(s) for s in summaries]
        _highlight(cells, same_period=key != "annual")
        rows.append(Row(key, label, cells))
    return rows


def count_wins(rows: list[Row]) -> list[int]:
    """Servis başına: kaç satırda en uygun."""
    return [sum(cell.highlight for cell in column) for column in zip(*(row.cells for row in rows))]


def suggested_groups(services: list[Service], selected: list[str]) -> list[list[Service]]:
    """Hazır karşılaştırmalar; sitede olmayan servis veya şu an açık olan karşılaştırma çıkmaz."""
    by_slug = {s.slug: s for s in services}
    return [[by_slug[slug] for slug in group] for group in SUGGESTIONS
            if all(slug in by_slug for slug in group) and list(group) != selected]
