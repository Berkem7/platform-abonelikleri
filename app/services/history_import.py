"""Arşivden toplanan eski fiyatların (scripts.collect_history) kontrolü ve eklenmesi.

Kural: sadece açık olan eklenir, kalanı sebebiyle raporlanır. Tahmin yapılmaz.
- Aynı tutarın art arda görüldüğü kopyalar tek dönem sayılır; dönem ilk görüldüğü günden başlar (tam gün değil).
- Gidip geri gelen tutar (kampanya olabilir) eklenmez. Düşüş ve %60'tan büyük artış ancak eski ve yeni
  tutar en az ikişer kopyada, en az iki hafta boyunca görülmüşse eklenir.
- Son dönem yayındaki fiyatla aynıysa yayındaki kaydın bilinmeyen tarihi doldurulur; fiyat yazılan tarihten
  önce de görülmüşse tarih yanlıştır ve düzeltilir.
- Tekrar yüklemede kayıt çoğalmaz: aynı tutar daha erken görülmüşse eski kaydın tarihi öne alınır.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.fetchers.base import SUSPICIOUS_INCREASE, Fetcher
from app.models import Plan, PricePoint, Service
from app.models.enums import PriceStatus, SourceType
from app.services.checks import plan_for_spec
from app.services.pricing import date_known, effective_date
from app.services.review import current_approved
from app.timeutil import to_istanbul

LASTING = timedelta(days=14)
MAX_GAP = timedelta(days=75)  # yayındaki fiyat arşivde yoksa: eski fiyat bundan önce görüldüyse tarih yazılmaz


@dataclass
class PriceRun:
    """Aynı tutarın görüldüğü dönem."""

    amount: Decimal
    first: date
    last: date
    url: str
    evidence: str | None
    copies: int = 1


@dataclass
class PlanImport:
    plan: Plan
    periods: list[PriceRun]
    current: PricePoint | None
    problems: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.plan.service.name} {self.plan.name} {self.plan.period}/{self.plan.channel}"


def group(copies: list[dict], key: str) -> list[PriceRun]:
    periods: list[PriceRun] = []
    for copy in sorted(copies, key=lambda c: c["ts"]):
        if key not in copy["prices"]:
            continue
        amount, day = Decimal(copy["prices"][key]), datetime.strptime(copy["ts"][:8], "%Y%m%d").date()
        if periods and periods[-1].amount == amount:
            periods[-1].last = day
            periods[-1].copies += 1
        else:
            periods.append(PriceRun(amount, day, day, copy["url"], copy.get("evidence")))
    return periods


def prepare(db: Session, service: Service, fetcher: Fetcher, pages: list[dict], today: date) -> list[PlanImport]:
    found = []
    for spec in fetcher.plans:
        plan = plan_for_spec(db, service, spec)
        periods = group([c for page in pages for c in page["copies"]], spec.key)
        if plan is None or not periods:
            continue
        item = PlanImport(plan, periods, current_approved(db, plan.id, today))
        item.problems = _problems(item)
        found.append(item)
    return found


def _problems(item: PlanImport) -> list[str]:
    if item.current is None:
        return ["yayında fiyat yok"]
    problems = []
    amounts = [p.amount for p in item.periods]
    lasting = {p.amount for p in item.periods if p.copies >= 2 and p.last - p.first >= LASTING}
    if amounts[-1] != item.current.amount:
        amounts.append(item.current.amount)
    if len(set(amounts)) != len(amounts):
        problems.append("fiyat gidip geri gelmiş (kampanya olabilir)")
    for old, new in zip(amounts, amounts[1:]):
        if new < old and not {old, new} <= lasting:
            problems.append(f"düşüş {old} → {new}")
        elif new > old * (1 + SUSPICIOUS_INCREASE) and not {old, new} <= lasting:
            problems.append(f"%60'tan büyük artış {old} → {new}")
    if date_known(item.current) and any(p.first >= effective_date(item.current) for p in item.periods if p.amount != item.current.amount):
        problems.append("yayındaki fiyatın bilinen tarihiyle çelişiyor")
    return problems


def apply(db: Session, item: PlanImport, admin_email: str, now: datetime) -> int:
    """Eski dönemleri ekler, yayındaki fiyatın bilinmeyen tarihini doldurur. Alarm gönderilmez. Eklenen kayıt sayısı."""
    current = item.current
    existing = {p.amount: p for p in item.plan.price_points if p.status == PriceStatus.APPROVED and p is not current}
    added, previous = 0, None
    for period in item.periods:
        if period.amount == current.amount:
            if current.effective_date_unknown or period.first < effective_date(current):
                _date_current(current, period.first, previous.last if previous else None, period.url, now)
            break
        if point := existing.get(period.amount):
            if point.date_is_latest and period.first <= point.effective_from:
                if period.first < point.effective_from:
                    point.effective_from, point.source_url, point.evidence_path = period.first, period.url, period.evidence
                if previous and (point.old_price_seen_on is None or previous.last > point.old_price_seen_on):
                    point.old_price_seen_on = previous.last
        else:
            db.add(PricePoint(
                plan=item.plan, amount=period.amount, currency=item.plan.currency, effective_from=period.first,
                date_is_latest=True, old_price_seen_on=previous.last if previous else None, observed_at=now,
                status=PriceStatus.APPROVED, source_type=SourceType.ARCHIVE, source_url=period.url, evidence_path=period.evidence,
                approved_by=admin_email, approved_at=now,
                note=f"Resmi sayfanın arşiv kopyalarından okundu: {period.first:%d.%m.%Y}–{period.last:%d.%m.%Y}, {period.copies} kopya.",
            ))
            added += 1
        previous = period
    else:  # yayındaki fiyat arşivde henüz yok: eski fiyattan sonra, ilk gördüğümüz günden önce başladı
        seen = to_istanbul(current.observed_at).date()
        if current.effective_date_unknown and timedelta(0) < seen - previous.last <= MAX_GAP:
            _date_current(current, seen, previous.last, None, now)
        elif current.effective_date_unknown:
            current.old_price_seen_on = previous.last  # tarih yazılmaz; sitede sadece ay aralığı görünür
    db.flush()
    return added


def _date_current(point: PricePoint, day: date, old_seen: date | None, url: str | None, now: datetime) -> None:
    replaced = f" (önce {point.effective_from:%d.%m.%Y} yazıyordu)" if point.effective_from and not point.effective_date_unknown else ""
    point.effective_from, point.effective_date_unknown = min(day, to_istanbul(point.observed_at).date()), False
    point.date_is_latest, point.old_price_seen_on = True, old_seen
    line = f"Geçerlilik tarihi arşivden bulundu: ilk görüldüğü gün {point.effective_from:%d.%m.%Y}{replaced}, {now:%Y-%m-%d %H:%M} UTC. {url or ''}".strip()
    point.note = f"{point.note}\n{line}" if point.note else line
