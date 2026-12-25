"""Geçmiş fiyat ekleme: Internet Archive'daki resmi sayfa kopyaları listelenir, fiyatı admin okuyup girer.

Kopyalar resmi CDX API'sinden sorulur (ayda en fazla bir kopya, tek istek). Program arşivdeki fiyatı okumaz.
"""

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import urlencode, urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.fetchers import get_fetcher
from app.fetchers.base import CDX_URL, PageClient, ParseError
from app.models import Plan, PricePoint
from app.models.enums import PriceStatus, SourceType
from app.schemas.admin import ARCHIVE_URL, ArchivePriceForm
from app.services.pricing import effective_date
from app.services.review import ReviewError, current_approved

FIRST_YEAR = 2020
MAX_COPIES = 120


@dataclass(frozen=True)
class Copy:
    day: date
    url: str


def official_urls(db: Session, plan: Plan) -> list[str]:
    """Bu paketin fiyatının göründüğü bilinen resmi adresler (tekrarsız)."""
    fetcher = get_fetcher(plan.service.slug)
    approved = db.scalars(select(PricePoint.source_url).where(
        PricePoint.plan_id == plan.id, PricePoint.status == PriceStatus.APPROVED, PricePoint.source_type != SourceType.ARCHIVE
    )).all()
    urls = [plan.source_url, *approved, *([fetcher.public_url(u) for u in fetcher.urls] if fetcher else []), plan.service.official_url]
    return list(dict.fromkeys(u for u in urls if u))


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def ensure_official(db: Session, plan: Plan, url: str) -> None:
    hosts = {_host(u) for u in official_urls(db, plan)}
    if urlsplit(url).scheme not in ("http", "https") or _host(url) not in hosts:
        raise ReviewError(f"Adres servisin resmi sitesinde olmalı ({', '.join(sorted(hosts)) or 'resmi adres kayıtlı değil'}).")


def list_copies(client: PageClient, url: str) -> list[Copy]:
    """Yeniden eskiye. Kopya yoksa boş liste; ulaşılamazsa FetchError."""
    query = urlencode({
        "url": url, "output": "json", "fl": "timestamp,original", "filter": "statuscode:200",
        "collapse": "timestamp:6", "from": FIRST_YEAR, "limit": -MAX_COPIES,
    })
    try:
        rows = json.loads(client.get(f"{CDX_URL}?{query}").text or "[]")
        copies = [Copy(datetime.strptime(ts, "%Y%m%d%H%M%S").date(), f"https://web.archive.org/web/{ts}/{original}")
                  for ts, original in rows[1:]]
    except (ValueError, TypeError) as exc:
        raise ParseError("Internet Archive beklenmeyen bir cevap verdi.") from exc
    return sorted((c for c in copies if ARCHIVE_URL.fullmatch(c.url)), key=lambda c: c.day, reverse=True)


def add_archive_price(db: Session, plan: Plan, admin_email: str, form: ArchivePriceForm, now: datetime) -> PricePoint:
    match = re.fullmatch(ARCHIVE_URL, form.archive_url)
    ensure_official(db, plan, match[2])
    try:
        seen = datetime.strptime(match[1], "%Y%m%d%H%M%S")
    except ValueError:
        raise ReviewError("Arşiv linkindeki tarih geçersiz.") from None
    if form.effective_from > seen.date():
        raise ReviewError(f"Geçerlilik tarihi kopyanın tarihinden ({seen:%d.%m.%Y}) sonra olamaz.")
    current = current_approved(db, plan.id, now.date())
    if current is None:
        raise ReviewError("Önce bu paketin güncel fiyatını ekleyin; yoksa eski fiyat güncelmiş gibi görünür.")
    if form.effective_from >= effective_date(current):
        raise ReviewError("Bu tarih yayındaki fiyattan yeni; geçmiş fiyat onu değiştiremez.")
    same_day = db.scalars(select(PricePoint.id).where(
        PricePoint.plan_id == plan.id, PricePoint.status == PriceStatus.APPROVED, PricePoint.effective_from == form.effective_from
    )).first()
    if same_day is not None:
        raise ReviewError("Bu paket için aynı tarihte onaylı bir fiyat zaten var.")
    point = PricePoint(
        plan=plan, amount=form.amount, currency=plan.currency, effective_from=form.effective_from, observed_at=now,
        status=PriceStatus.APPROVED, source_type=SourceType.ARCHIVE, source_url=form.archive_url,
        date_is_latest=form.effective_from == seen.date(),  # zam günü değil, kopyanın tarihi yazıldıysa tam gün sayılmaz
        approved_by=admin_email, approved_at=now, note=form.note,
    )
    db.add(point)
    db.flush()  # alarm gönderilmez: yayındaki fiyat değişmedi
    return point
