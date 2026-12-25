"""Planlı kontrolün (11:00, 20:00) özet e-postası: kaç paket gerçekten okundu, hangilerine zam geldi.

Her planlı kontrolden sonra tek e-posta gider. "Hepsi kontrol edildi" sadece her
aktif paketin fiyatı o kontrolde gerçekten okunduysa yazılır (check_runs.details); okunamayan varsa adı yazılır.
"Zam geldi" sadece iki ayrı kontrolde aynı görülüp kesinleşen fiyat için yazılır.
"""

import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.email.sender import try_send_email
from app.fetchers import get_fetcher
from app.models import Category, CheckRun, JobMark, NewsAlert, Plan, PricePoint, Service
from app.models.enums import CheckMode, PriceStatus
from app.services.checks import UNCONFIRMED, package_label
from app.services.pricing import COPY_READ
from app.templating import format_money, format_pct
from app.timeutil import MONTHS_FULL, to_istanbul

logger = logging.getLogger("app.summary")

MARK = "check-summary"  # job_marks: özeti gönderilen son planlı saat
LATE = timedelta(minutes=45)  # kontrol bundan geç bittiyse e-postada "gecikmeli" yazar
NEWS_AGE = timedelta(days=7)
NEWS_SITES = 2  # tek bir haber yanlış olabilir
LOW_DISK = 1024 ** 3  # 1 GB'ın altında: disk dolarsa kanıt ve yedek kaydedilemez, fiyat kontrolü durur


@dataclass(frozen=True)
class Change:
    service: str
    label: str
    old: Decimal
    new: Decimal
    currency: str
    source_url: str | None

    @property
    def is_rise(self) -> bool:
        return self.new > self.old


@dataclass
class Summary:
    slot: datetime
    started: datetime | None = None
    finished: datetime | None = None
    categories: list[tuple[str, int, int]] = field(default_factory=list)  # ad, platform, paket
    total: int = 0
    read: int = 0
    changes: list[Change] = field(default_factory=list)
    unread: list[tuple[str, list[str], bool]] = field(default_factory=list)  # servis, paketler, uzun süredir mi
    unconfirmed: list[str] = field(default_factory=list)  # farklı fiyat bir kez görüldü, henüz kesin değil
    copies: list[tuple[str, int, str]] = field(default_factory=list)  # arşiv kopyasından okunan: servis, paket, kopyanın günü
    waiting: list[str] = field(default_factory=list)  # daha önce bildirilmiş, onay bekleyen fiyatlar
    news: list[tuple[str, str, list[str]]] = field(default_factory=list)  # servis, resmi adres, haber linkleri
    by_hand: list[tuple[str, list[str], str]] = field(default_factory=list)  # giriş isteyen sayfa: servis, paketler, adres
    # Fiyatı giriş isteyen, teklifine herkese açık sayfadan bakılan öğrenci paketleri: servis, paket, değişiklik, adres
    offers: list[tuple[str, str, str, str]] = field(default_factory=list)

    @property
    def services(self) -> int:
        return sum(count for _, count, _ in self.categories)

    @property
    def manual(self) -> int:
        return sum(len(labels) for _, labels, _ in self.by_hand)


def _active_services(db: Session) -> list[Service]:
    query = select(Service).join(Category).where(Service.is_active.is_(True)).options(selectinload(Service.plans))
    return list(db.scalars(query.order_by(Category.sort_order, Service.slug)))


def _runs(db: Session, slot: datetime) -> list[CheckRun]:
    query = select(CheckRun).where(CheckRun.started_at >= slot, CheckRun.result.is_not(None)).order_by(CheckRun.id)
    return list(db.scalars(query))


def _seen_offers(runs: list[CheckRun]) -> dict[int, str]:
    return {int(plan_id): problem for run in runs for plan_id, problem in (run.details or {}).get("offers", {}).items()}


def _by_hand(service: Service) -> set[int]:
    """Fiyatı giriş isteyen ve teklifine de bakılamayan paketler."""
    fetcher = get_fetcher(service.slug)
    watched = {(s.name, s.period, s.channel) for s in fetcher.offer_plans} if fetcher else set()
    return {p.id for p in service.plans if p.is_active and p.manual_check and (p.name, p.period, p.channel) not in watched}


def _unread(services: list[Service], runs: list[CheckRun]) -> dict[int, list[Plan]]:
    seen = {plan_id for run in runs for plan_id in (run.details or {}).get("read", ())} | _seen_offers(runs).keys()
    missing = {
        s.id: [p for p in sorted(s.plans, key=lambda p: (p.sort_order, p.id)) if p.is_active and p.id not in seen | _by_hand(s)]
        for s in services
    }
    return {service_id: plans for service_id, plans in missing.items() if plans}


def unread_services(db: Session, slot: datetime) -> list[tuple[int, str]]:
    """Bu planlı kontrolde en az bir paketi okunamamış, yeniden bakılabilecek servisler (id, slug)."""
    services = _active_services(db)
    missing = _unread(services, _runs(db, slot))
    return [(s.id, s.slug) for s in services
            if s.id in missing and s.check_mode == CheckMode.AUTO and get_fetcher(s.slug) is not None]


def _raise_news(db: Session, service: Service, slot: datetime) -> list[str]:
    """Resmi sayfasına canlı bakılamayan serviste, zammı en az iki ayrı haber sitesi yazdıysa linkleri."""
    fetcher = get_fetcher(service.slug)
    by_hand = any(p.is_active and p.manual_check for p in service.plans)
    if fetcher is not None and not fetcher.archived_pages and service.check_mode == CheckMode.AUTO and not by_hand:
        return []
    alerts = db.scalars(select(NewsAlert).where(NewsAlert.service_id == service.id, NewsAlert.found_at >= slot - NEWS_AGE))
    sites = {(urlsplit(a.url).hostname or "").removeprefix("www."): a.url for a in alerts}
    return list(sites.values()) if len(sites) >= NEWS_SITES else []


def build_summary(db: Session, slot: datetime) -> Summary:
    services, runs = _active_services(db), _runs(db, slot)
    missing, offers = _unread(services, runs), _seen_offers(runs)
    last = {run.service_id: run for run in runs}
    summary = Summary(
        slot,
        started=min((r.started_at for r in runs), default=None),
        finished=max((r.finished_at for r in runs if r.finished_at), default=None),
    )

    counts: dict[str, list[int]] = {}
    for service in services:
        plans = [p for p in sorted(service.plans, key=lambda p: (p.sort_order, p.id)) if p.is_active]
        lines = (last[service.id].message or "").splitlines() if service.id in last else []
        count = counts.setdefault(service.category.name, [0, 0])
        count[0] += 1
        count[1] += len(plans)
        unread = missing.get(service.id, [])
        summary.total += len(plans)
        manual = [p for p in plans if p.id in _by_hand(service)]
        watched = [p for p in plans if p.id in offers]
        looked = len(plans) - len(unread) - len(manual) - len(watched)
        summary.read += looked
        summary.offers += [(service.name, package_label(p), offers[p.id], p.source_url or service.official_url or "") for p in watched]
        if manual:
            url = next((p.source_url for p in manual if p.source_url), service.official_url or "")
            summary.by_hand.append((service.name, [package_label(p) for p in manual], url))
        if unread:
            long = service.check_mode == CheckMode.MANUAL or any("gündür" in x or "günden uzun" in x for x in lines)
            summary.unread.append((service.name, [package_label(p) for p in unread], long))
        if any(line.startswith(UNCONFIRMED) for line in lines):
            summary.unconfirmed.append(service.name)
        copy = next((line.rsplit(" — ", 1)[1] for line in lines if line.startswith(COPY_READ)), None)
        if copy:
            summary.copies.append((service.name, looked, copy))
        if links := _raise_news(db, service, slot):
            summary.news.append((service.name, service.official_url or "", links))
    summary.categories = [(name, *numbers) for name, numbers in counts.items()]

    old = {c["price_id"]: Decimal(c["old"]) for run in runs for c in (run.details or {}).get("changes", ())}
    points = db.scalars(
        select(PricePoint).join(Plan).join(Service)
        .where(Service.is_active.is_(True), Plan.is_active.is_(True), PricePoint.status != PriceStatus.REJECTED,
               PricePoint.id.in_(list(old)) | (PricePoint.status == PriceStatus.PENDING))
        .order_by(Service.name, PricePoint.id)
    )
    for point in points:
        name, label = point.plan.service.name, package_label(point.plan)
        if point.id in old:
            summary.changes.append(Change(name, label, old[point.id], point.amount, point.currency, point.source_url))
        else:
            summary.waiting.append(f"{name} — {label}: {format_money(point.amount, point.currency)}")
    return summary


# ---------- E-posta ----------


def _names(changes: list[Change]) -> str:
    names = list(dict.fromkeys(c.service for c in changes))
    return ", ".join(names[:4]) + (f" ve {len(names) - 4} platform daha" if len(names) > 4 else "")


def _change_block(changes: list[Change]) -> str:
    return "\n".join(
        f"{i}) {c.service} — {c.label}\n"
        f"   {format_money(c.old, c.currency)} → {format_money(c.new, c.currency)} ({format_pct((c.new - c.old) / c.old * 100)})\n"
        f"   Kaynak: {c.source_url}"
        for i, c in enumerate(changes, 1)
    )


def summary_email(summary: Summary, site: str) -> tuple[str, str]:
    """(konu, metin). Metin sadece özette olanı söyler; eksik okunan paket varsa "hepsi" demez."""
    slot = to_istanbul(summary.slot)
    when = f"{slot.day} {MONTHS_FULL[slot.month - 1]} {slot:%H:%M}"
    rises = [c for c in summary.changes if c.is_rise]
    drops = [c for c in summary.changes if not c.is_rise]
    offers, changed_offers = len(summary.offers), [o for o in summary.offers if o[2]]
    complete = summary.total > 0 and summary.read + summary.manual + offers == summary.total
    if not complete:
        checked = f"{summary.read + offers}/{summary.total} paket kontrol edildi"
    elif summary.manual or offers:  # fiyatı giriş isteyen paket varken "hepsi" denmez
        checked = f"{summary.read} paket kontrol edildi"
        if offers:
            checked += f", {offers} öğrenci paketi {'DEĞİŞMİŞ OLABİLİR' if changed_offers else 'duruyor'}"
        if summary.manual:
            checked += f", {summary.manual} paket elle"
    else:
        checked = f"{summary.total} paketin hepsi kontrol edildi"

    if rises:
        subject = f"🔔 ZAM VAR: {_names(rises)} — {checked} ({when})"
    elif drops:
        subject = f"🔻 Zam yok, fiyatı düşen var: {_names(drops)} — {checked} ({when})"
    else:
        result = "Kesinleşen zam yok" if summary.unconfirmed else "Yeni zam yok" if summary.waiting else "Zam yok"
        subject = f"{'✅' if complete and not changed_offers else '⚠️'} {result} — {checked} ({when})"

    parts = []
    if complete and (summary.manual or offers):
        parts.append(f"{slot:%H:%M} kontrolü bitti. {summary.services} platformda {summary.read} paketin fiyatını tek tek kontrol ettim."
                     + (f" {offers} öğrenci paketinin Google'daki sayfasına da baktım." if offers else "")
                     + (f" {summary.manual} tanesi giriş istiyor, ona ben bakamıyorum (aşağıda yazıyor)." if summary.manual else ""))
    elif complete:
        parts.append(f"{slot:%H:%M} kontrolü bitti. {summary.services} platformun {summary.total} paketinin hepsini tek tek, "
                     "eksiksiz kontrol ettim.")
    else:
        parts.append(f"{slot:%H:%M} kontrolü bitti. {summary.services} platformun {summary.total} paketinden {summary.read + offers} tanesini "
                     f"kontrol edebildim, {summary.total - summary.read - summary.manual - offers} tanesi okunamadı (aşağıda yazıyor).")
    if rises:
        rest = summary.read - len(rises)
        parts.append(f"SONUÇ: {len(rises)} PAKETE ZAM GELDİ. Kontrol edip onayla:\n\n{_change_block(rises)}\n\n"
                     f"{'Bu fiyatlar' if len(rises) > 1 else 'Bu fiyat'} resmi kaynakta iki ayrı kontrolde aynı görüldü."
                     + (f" Diğer {rest} pakette zam yok." if rest else ""))
    elif summary.unconfirmed:
        parts.append("SONUÇ: KESİNLEŞMİŞ ZAM YOK.")
    elif complete and summary.waiting:
        parts.append("SONUÇ: YENİ ZAM YOK.")
    elif complete and (summary.manual or offers):
        parts.append("SONUÇ: BU FİYATLARIN HİÇBİRİNDE ZAM YOK.")
    elif complete:
        parts.append("SONUÇ: HİÇBİRİNDE ZAM YOK. Sitedeki fiyatlar resmi kaynaklarla aynı.")
    else:
        parts.append("SONUÇ: OKUNANLARIN HİÇBİRİNDE ZAM YOK.")
    if drops:
        parts.append(f"Fiyatı düşenler (kontrol edip onayla):\n\n{_change_block(drops)}")
    if summary.changes:
        parts.append(f"Sitede yayınlamak için onayla:\n{site}/yonetim\nSen onaylayana kadar sitede eski fiyat görünür.")
    if summary.unconfirmed:
        parts.append(f"Henüz kesin değil: {', '.join(summary.unconfirmed)} için farklı bir fiyat ilk kez görüldü. Sonraki "
                     "kontrollerde de aynı çıkarsa zam diye yazacağım. Şimdilik bir şey yapma.")
    if summary.unread:
        rows = [f"- {name}: {', '.join(labels)}" + (" (uzun süredir okunamıyor, elle bakmak gerekiyor)" if long else "")
                for name, labels, long in summary.unread]
        parts.append("Okunamayanlar (sitede son bilinen fiyat duruyor, sonraki kontrolde yeniden bakacağım):\n" + "\n".join(rows))
    if changed_offers:
        parts.append("Öğrenci paketinde değişiklik olabilir, bir bak:\n" + "\n".join(
            f"- {name}, {label}: {problem}\n  {url}" for name, label, problem, url in changed_offers))
    elif summary.offers:
        parts.append("Öğrenci paketleri: " + ", ".join(label for _, label, _, _ in summary.offers)
                     + ". Google'ın öğrenci sayfasında duruyor: Türkiye dahil, süre en fazla 4 yıl. "
                     "Google bu sayfada fiyat yazmıyor, o yüzden fiyatın aynı kaldığını buradan bilemem.")
    if moved := sorted({c.service for c in summary.changes} & {o[0] for o in summary.offers}):
        parts.append(f"{', '.join(moved)} fiyatı değişti; öğrenci fiyatı da değişmiş olabilir:\n"
                     + "\n".join(dict.fromkeys(url for name, _, _, url in summary.offers if name in moved)))
    for name, labels, url in summary.by_hand:
        parts.append(f"Elle bakılanlar (sayfası giriş istiyor, ben göremiyorum):\n- {name}: {', '.join(labels)}\n"
                     f"Zam geldiğini duyarsan buradan bak: {url}")
    if summary.waiting:
        parts.append("Daha önce bulunan, hâlâ onayını bekleyenler:\n" + "\n".join(f"- {line}" for line in summary.waiting)
                     + f"\n{site}/yonetim")
    for name, url, links in summary.news:
        parts.append(f"Kesin değil, kendin bak: {name} zammını {len(links)} haber sitesi yazdı ama bütün fiyatlarına canlı bakamıyorum.\n"
                     f"Resmi sayfa: {url}\nHaberler:\n" + "\n".join(f"- {link}" for link in links))
    parts.append("Kategori kategori bakılanlar:\n" + "\n".join(
        f"- {name}: {services} platform, {plans} paket" for name, services, plans in summary.categories))
    for name, count, day in summary.copies:
        parts.append(f"Not: {name} sitesi programlara kapalı. {count} paketine canlı sayfadan değil, resmi sayfanın {day} tarihli "
                     "kopyasından baktım.")
    if summary.started and summary.finished:
        start, end = to_istanbul(summary.started), to_istanbul(summary.finished)
        late = f" (planlanan {slot:%H:%M}, gecikmeli yapıldı)" if summary.finished - summary.slot > LATE else ""
        parts.append(f"Kontrol saati: {start:%d.%m.%Y %H:%M}–{end:%H:%M}{late}")
    return subject, "\n\n".join(parts) + "\n"


# ---------- Gönderim ----------


def disk_warning(folder: Path) -> str:
    free = shutil.disk_usage(folder).free
    if free >= LOW_DISK:
        return ""
    return (f"\nDİKKAT: Diskte {free // 1024 ** 2} MB yer kaldı. Disk dolarsa sayfa kopyaları ve yedekler kaydedilemez, "
            "fiyat kontrolü durur. Yer açılmalı veya disk büyütülmeli.\n")


def summary_due(db: Session, slot: datetime) -> bool:
    """Bu planlı saatin özeti gitmedi mi? İlk kurulumda geçmiş kontrol için özet gönderilmez. Commit etmez."""
    mark = db.get(JobMark, MARK)
    if mark is None:
        db.add(JobMark(name=MARK, done_at=slot))
        return False
    return mark.done_at < slot


def send_summary(db: Session, slot: datetime) -> bool:
    """Gönderilemezse işaret konmaz, sonra yeniden denenir. Commit etmez."""
    settings = get_settings()
    if settings.admin_notify_email:
        summary = build_summary(db, slot)
        subject, text = summary_email(summary, settings.site_url.rstrip("/"))
        if not try_send_email(settings.admin_notify_email, subject, text + disk_warning(settings.data_path)):
            return False
        logger.info("Kontrol özeti gönderildi: %d/%d paket okundu, %d değişiklik", summary.read, summary.total, len(summary.changes))
    else:
        logger.warning("ADMIN_NOTIFY_EMAIL tanımlı değil; kontrol özeti gönderilmedi.")
    db.merge(JobMark(name=MARK, done_at=slot))
    return True
