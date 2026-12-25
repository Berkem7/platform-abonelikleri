"""Resmi sayfa kontrolü: okuyucu sonucu yayındaki onaylı fiyatla karşılaştırılır.

- Aynıysa: sadece check_runs kaydı (sitedeki "Son kontrol" güncellenir), fiyat kaydı açılmaz.
- Farklıysa (yeni, değişmiş veya şüpheli): pending fiyat kaydı açılır (kaynak linki + kanıt
  kopyasıyla). Okuyucu asla approved yazmaz. Aynı tutarda bekleyen kayıt varsa tekrar açılmaz;
  o kaydın kaynağı yoksa (ör. seed) resmi sayfa linki ve kanıt kopyası ona eklenir.
- Okunamazsa: failed; fiyat tahmin edilmez, yayındaki fiyat aynen kalır.
- Site engellerse veya robots.txt izin vermezse: servis "elle kontrol" moduna alınır.
Her kontrol check_runs'a yazılır. Admin'e e-posta sadece yeni durumda gider: yeni bir fiyat onaya
düştüyse veya kontrol önceki kontrolden farklı bir sebeple başarısız olduysa. Aynı hata her
kontrolde tekrar ederse veya fiyat zaten onay bekliyorsa yeniden e-posta gitmez. Gönderilemeyen e-posta
sonraki kontrolde yeniden denenir (MAIL_FAILED satırı).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import takewhile
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.email.sender import try_send_email
from app.fetchers import get_fetcher
from app.fetchers.app_store import NOT_LISTED
from app.fetchers.base import (
    EVIDENCE_DIR,
    BlockedError,
    Fetcher,
    NotListedError,
    Page,
    PageClient,
    PlanCheck,
    PlanSpec,
    RateLimitedError,
    RobotsDisallowedError,
    Verdict,
    run_fetcher,
    save_evidence,
)
from app.models import CheckRun, Plan, PricePoint, Service
from app.models.base import utcnow
from app.models.enums import Channel, CheckMode, CheckResult, CheckTrigger, PriceStatus
from app.services.pricing import COPY_READ
from app.services.review import current_approved
from app.templating import CHANNEL_LABEL, format_date, format_money, format_pct
from app.text import turkish_sort_key
from app.timeutil import to_istanbul

logger = logging.getLogger("app.checks")

# Sonuç önceliği: en kötüsü kontrolün genel sonucu olur
_SEVERITY = [CheckResult.UNCHANGED, CheckResult.CHANGED, CheckResult.SUSPICIOUS, CheckResult.FAILED]
RESULT_LABELS = {
    CheckResult.UNCHANGED: "Değişiklik yok",
    CheckResult.CHANGED: "Farklı fiyat görüldü",
    CheckResult.SUSPICIOUS: "Şüpheli fiyat görüldü",
    CheckResult.FAILED: "Kontrol başarısız",
}

BLOCKED_PAGE = "Ek sayfa engelledi, 30 gün istenmeyecek:"  # check_runs.message satırı; _blocked_pages bunu arar
BLOCKED_PAGE_WAIT = timedelta(days=30)
MAIL_FAILED = "E-posta gönderilemedi; sonraki kontrolde yeniden denenecek."  # check_runs.message satırı
UNREAD_PATIENCE = timedelta(days=2)  # servis bu kadar süre ve en az bu kadar kontrolde okunamazsa haber verilir
UNREAD_CHECKS = 3
NOT_LISTED_PATIENCE = timedelta(days=7)  # listesi değişken uygulamada paket bu kadar görünmezse haber verilir
# Tek okumaya güvenilmez: App Store bir kez yanlış fiyat gösterebiliyor (Duolingo, 23 Aralık 2026). Farklı fiyat
# ancak en az bu kadar arayla yapılan iki kontrolde aynı çıkarsa onaya düşer ve admin'e yazılır.
CONFIRM_GAP = timedelta(hours=3)
SUSPICIOUS_GAP = timedelta(hours=20)  # düşüş veya %60'tan büyük artış: iki kontrol ayrı günlerde olmalı
UNCONFIRMED = "Bir kez görüldü, sonraki kontrolde doğrulanacak:"  # check_runs.message satırı; _first_seen bunu arar
_INTERNAL_LINES = (UNCONFIRMED, COPY_READ, MAIL_FAILED)  # e-postaya yazılmayan, yeni durum sayılmayan satırlar


class CheckSkipped(Exception):
    """Servis otomatik kontrol edilemez (okuyucu yok, elle kontrol modunda veya pasif)."""


@dataclass
class CheckOutcome:
    run: CheckRun
    created: list[PricePoint] = field(default_factory=list)
    # Bu kontrolde onaya düşen fiyatlar, e-posta için: (paket etiketi, kontrol)
    found: list[tuple[str, PlanCheck]] = field(default_factory=list)
    quiet: bool = False  # beklenen geçici durum veya henüz doğrulanmamış fiyat: e-posta gitmez
    copies: dict[str, datetime] = field(default_factory=dict)  # arşiv kopyasından okunduysa: adres → kopyanın anı
    first_seen: datetime | None = None  # doğrulanan fiyatın ilk görüldüğü kontrol


def package_label(plan: Plan | PlanSpec) -> str:
    """Standart (aylık) · App Store"""
    label = f"{plan.name} ({'aylık' if plan.period == 'monthly' else 'yıllık'})"
    return label if plan.channel == Channel.WEB else f"{label} · {CHANNEL_LABEL[plan.channel]}"


def plan_for_spec(db: Session, service: Service, spec: PlanSpec) -> Plan | None:
    return db.scalars(
        select(Plan).where(
            Plan.service_id == service.id,
            Plan.name == spec.name,
            Plan.period == spec.period,
            Plan.channel == spec.channel,
        )
    ).one_or_none()


def previous_prices(db: Session, fetcher: Fetcher, today: date) -> dict[str, Decimal | None]:
    """Okuyucunun her paketi için yayındaki onaylı fiyat (yoksa None)."""
    service = db.scalars(select(Service).where(Service.slug == fetcher.service_slug)).one_or_none()
    prices: dict[str, Decimal | None] = {}
    for spec in fetcher.plans:
        plan = plan_for_spec(db, service, spec) if service else None
        current = current_approved(db, plan.id, today) if plan else None
        prices[spec.key] = current.amount if current and current.currency == spec.currency else None
    return prices


def ensure_checkable(service: Service) -> Fetcher:
    if not service.is_active:
        raise CheckSkipped(f"{service.name} pasif.")
    if service.check_mode == CheckMode.MANUAL:
        raise CheckSkipped(f"{service.name} elle kontrol modunda.")
    fetcher = get_fetcher(service.slug)
    if fetcher is None:
        raise CheckSkipped(f"{service.name} için okuyucu yok.")
    return fetcher


def _worse(a: CheckResult, b: CheckResult) -> CheckResult:
    return max(a, b, key=_SEVERITY.index)


def _existing_pending(db: Session, plan: Plan, check: PlanCheck) -> PricePoint | None:
    return db.scalars(
        select(PricePoint).where(
            PricePoint.plan_id == plan.id,
            PricePoint.status == PriceStatus.PENDING,
            PricePoint.amount == check.result.amount,
            PricePoint.currency == check.result.currency,
        ).order_by(PricePoint.id)
    ).first()


def _blocked_pages(db: Session, service: Service, fetcher: Fetcher, now: datetime) -> frozenset[str]:
    """Son 30 günde bizi engelleyen isteğe bağlı ek sayfalar: engel aşılmaya çalışılmaz, tekrar istenmez."""
    return frozenset(
        url for url in fetcher.optional_pages
        if db.scalar(
            select(CheckRun.id).where(
                CheckRun.service_id == service.id,
                CheckRun.started_at > now - BLOCKED_PAGE_WAIT,
                CheckRun.message.contains(f"{BLOCKED_PAGE} {url} —", autoescape=True),
            ).limit(1)
        ) is not None
    )


def _mailable(message: str | None) -> str:
    return "\n".join(line for line in (message or "").splitlines() if not line.startswith(_INTERNAL_LINES))


def _first_seen(db: Session, run: CheckRun, line: str, gap: timedelta) -> datetime | None:
    """Aynı farklı fiyat daha önce, en az gap önceki bir kontrolde de görüldüyse o kontrolün zamanı.

    Arada fiyatın başka türlü okunduğu bir kontrol varsa baştan başlanır; sayfanın hiç okunamadığı kontroller sayılmaz.
    """
    first = None
    earlier = db.scalars(
        select(CheckRun)
        .where(CheckRun.service_id == run.service_id, CheckRun.id < run.id, CheckRun.result.is_not(None))
        .order_by(CheckRun.id.desc()).limit(40)
    )
    for old in earlier:
        message = old.message or ""
        if line in message.splitlines():
            first = old.started_at
        elif not message.startswith("Okunamadı:"):
            break
    return first if first is not None and run.started_at - first >= gap else None


def _pending_note(check: PlanCheck, trigger: CheckTrigger, local_file: bool) -> str:
    previous = format_money(check.previous, check.spec.currency) if check.previous is not None else "—"
    note = (
        f"Otomatik kontrol ({trigger.value}): yayındaki {previous} → okunan "
        f"{format_money(check.result.amount, check.result.currency)}."
    )
    if check.verdict == Verdict.SUSPICIOUS:
        note = f"ŞÜPHELİ: {check.reason} {note}"
    if local_file:
        note += " Kaynak: yerel dosya (deneme)."
    return f"{note}\nSayfada: {check.result.raw_snippet}"


def check_service(
    db: Session,
    service: Service,
    trigger: CheckTrigger,
    client: PageClient,
    clock: Callable[[], datetime] = utcnow,
    html: str | None = None,
    evidence_dir: Path | None = None,
    notify: bool = True,
) -> CheckOutcome:
    """Tek servisi kontrol eder. Commit etmez; çağıran yönetir. Otomatik kontrol edilemezse CheckSkipped.

    notify=False: servis için ayrı e-posta gitmez; sonuç planlı kontrolün özet e-postasında yazar (check_summary).
    """
    fetcher = ensure_checkable(service)
    started = clock()
    run = CheckRun(service=service, started_at=started, trigger=trigger)
    db.add(run)
    db.flush()

    today = to_istanbul(started).date()
    report = run_fetcher(fetcher, client, previous_prices(db, fetcher, today), evidence_dir, html=html,
                         skip_urls=_blocked_pages(db, service, fetcher, started))
    if html is not None:
        # Yerel dosyayla deneme: kanıt olarak o dosya saklanır
        page = Page(url=f"{fetcher.url} (yerel dosya)", status=200, text=html, fetched_at=started)
        report.evidence_path = save_evidence(fetcher.service_slug, page, evidence_dir or EVIDENCE_DIR)

    outcome = CheckOutcome(run, copies=report.copy_times)
    blocked = overdue = False  # overdue: beklenen geçici durum çok uzadı, haber verilir
    result = CheckResult.UNCHANGED
    lines: list[str] = []
    read: list[int] = []  # fiyatı bu kontrolde gerçekten okunan paketler

    if report.error is not None:
        result = CheckResult.FAILED
        lines.append(f"Okunamadı: {report.error}")
        if isinstance(report.error, (NotListedError, RateLimitedError)):
            outcome.quiet = _read_since(db, service, started - NOT_LISTED_PATIENCE)
            if overdue := not outcome.quiet:
                lines.append(f"Fiyat en az {NOT_LISTED_PATIENCE.days} gündür okunamıyor; resmi sayfadan veya uygulamadan elle bakılmalı.")
        if blocked := isinstance(report.error, (BlockedError, RobotsDisallowedError)):
            # Engel veya robots.txt yasağı kalıcıdır: her kontrolde yeniden denenmez
            service.check_mode = CheckMode.MANUAL
            lines.append("Servis elle kontrol moduna alındı; engel aşılmaya çalışılmaz.")
        lines.append("Yayındaki fiyatlar aynen kaldı.")

    for url, error in getattr(fetcher, "page_errors", {}).items():
        closed = isinstance(error, (BlockedError, RobotsDisallowedError))
        lines.append(f"{BLOCKED_PAGE if closed else 'Ek sayfa okunamadı:'} {url} — {error}")
        blocked = blocked or closed and bool(fetcher.optional_pages.get(url))  # oradaki paketler artık okunamayacak: haber ver

    for check in report.checks:
        label = package_label(check.spec)
        plan = plan_for_spec(db, service, check.spec)
        if plan is None:
            result = _worse(result, CheckResult.FAILED)
            lines.append(f"{label}: veritabanında bu paket yok; okuyucu eşlemesi kontrol edilmeli.")
            continue
        if check.verdict not in (Verdict.SKIPPED, Verdict.MISSING, Verdict.INVALID):
            read.append(plan.id)
        if check.verdict == Verdict.UNCHANGED:
            continue
        if check.verdict == Verdict.SKIPPED:
            lines.append(f"{label}: {check.reason} Yayındaki fiyat aynen kaldı.")
            if check.reason == NOT_LISTED and not _listed_since(db, run, label, started - NOT_LISTED_PATIENCE):
                result, overdue = _worse(result, CheckResult.FAILED), True
                lines.append(f"{label}: en az {NOT_LISTED_PATIENCE.days} gündür listede yok; uygulamadan elle bakılmalı.")
            continue
        if check.verdict in (Verdict.MISSING, Verdict.INVALID):
            result = _worse(result, CheckResult.FAILED)
            lines.append(f"{label}: {check.reason} Tahmin edilmedi.")
            continue

        seen_at = report.copy_times.get(check.result.page_url)  # arşiv kopyası: fiyat o günün fiyatıdır
        if seen_at is not None and check.previous is not None:
            current = current_approved(db, plan.id, today)
            if current is not None and seen_at < current.observed_at:
                lines.append(f"{label}: arşiv kopyası yayındaki fiyattan eski; değişiklik sayılmadı.")
                continue

        # Yeni, değişmiş veya şüpheli fiyat: iki ayrı kontrolde aynı çıkarsa onaya düşer
        result = _worse(result, CheckResult.SUSPICIOUS if check.verdict == Verdict.SUSPICIOUS else CheckResult.CHANGED)
        amount = format_money(check.result.amount, check.result.currency)
        existing = _existing_pending(db, plan, check)
        if existing is not None:
            if existing.source_url is None:
                # Kaynaksız bekleyen kayıt (ör. seed): tutar ve durum değişmez, resmi kaynak ve kanıt eklenir
                existing.source_type = fetcher.source_type_for(check.result.page_url)
                existing.source_url = fetcher.public_url(check.result.page_url)
                existing.evidence_path = report.evidence_for(check.result.page_url)
                existing.note = (f"{existing.note}\n" if existing.note else "") + _pending_note(
                    check, trigger, local_file=html is not None
                ).replace("Otomatik kontrol", "Resmi sayfada aynı tutar görüldü; kontrol", 1)
                lines.append(f"{label}: {amount} zaten onay bekliyor; resmi kaynak ve kanıt eklendi.")
            else:
                lines.append(f"{label}: {amount} zaten onay bekliyor.")
            continue
        first_seen = None
        if check.previous is not None:  # sitede fiyatı olan pakette "zam" demeden önce ikinci kontrol beklenir
            sighting = f"{UNCONFIRMED} {label}: {amount}"
            gap = SUSPICIOUS_GAP if check.verdict == Verdict.SUSPICIOUS else CONFIRM_GAP
            first_seen = _first_seen(db, run, sighting, gap)
            if first_seen is None:
                lines.append(sighting)
                continue
            outcome.first_seen = min(filter(None, (outcome.first_seen, first_seen)))
        point = PricePoint(
            plan=plan,
            amount=check.result.amount,
            currency=check.result.currency,
            effective_from=None,
            observed_at=seen_at or first_seen or started,
            status=PriceStatus.PENDING,
            source_type=fetcher.source_type_for(check.result.page_url),
            source_url=fetcher.public_url(check.result.page_url),
            evidence_path=report.evidence_for(check.result.page_url),
            note=_pending_note(check, trigger, local_file=html is not None),
        )
        db.add(point)
        outcome.created.append(point)
        outcome.found.append((label, check))
        prefix = "ŞÜPHELİ " if check.verdict == Verdict.SUSPICIOUS else ""
        lines.append(f"{label}: {prefix}yeni fiyat {amount} onaya düştü. {check.reason}".rstrip())

    offers: dict[str, str] = {}  # fiyatı giriş isteyen paket → teklifindeki değişiklik (boş: sürüyor)
    for spec in fetcher.offer_plans:
        problem = getattr(fetcher, "offers", {}).get(spec.key)
        plan = plan_for_spec(db, service, spec)
        if problem is None or plan is None:
            continue
        offers[str(plan.id)] = problem
        if problem:
            lines.append(f"{package_label(spec)}: {problem}")

    if result == CheckResult.FAILED and not blocked and not overdue and not outcome.quiet:
        # Tek başarısız okuma için e-posta gitmez; sonraki kontrolde yeniden denenir
        outcome.quiet = not _unread_too_long(db, run, started - UNREAD_PATIENCE)
        if not outcome.quiet:
            lines.append(f"Bu servisin fiyatı {UNREAD_PATIENCE.days} günden uzun süredir tam okunamıyor.")
    run.result = result
    run.finished_at = clock()
    if not lines:
        lines.append("Tüm fiyatlar yayındakiyle aynı.")
    lines += [f"{COPY_READ} {_original(url)} — {format_date(to_istanbul(taken).date())}" for url, taken in report.copy_times.items()]
    run.message = "\n".join(lines)
    if any(line.startswith(UNCONFIRMED) for line in lines) and not _mailable(run.message):
        outcome.quiet = True  # sadece henüz doğrulanmamış fiyat var
    db.flush()
    run.details = {
        "read": read,
        "offers": offers,
        "changes": [
            {"price_id": point.id, "old": str(check.previous)}
            for point, (_, check) in zip(outcome.created, outcome.found, strict=True) if check.previous is not None
        ],
    }
    db.flush()

    if notify and is_new_situation(db, outcome) and not notify_admin(service, outcome):
        run.message += f"\n{MAIL_FAILED}"
        db.flush()
    return outcome


def _listed_since(db: Session, run: CheckRun, label: str, since: datetime) -> bool:
    """Paket bu tarihten sonra bir kontrolde listede göründü mü? Sayfanın hiç okunamadığı kontroller sayılmaz."""
    runs = db.scalars(
        select(CheckRun).where(
            CheckRun.service_id == run.service_id, CheckRun.id != run.id,
            CheckRun.started_at >= since, CheckRun.result.is_not(None),
        )
    )
    absent = (f"{label}: {NOT_LISTED}", f"{label}: Paket sayfada bulunamadı.", "Okunamadı:")
    return any(not any(line.startswith(absent) for line in (r.message or "").splitlines()) for r in runs)


def _unread_too_long(db: Session, run: CheckRun, since: datetime) -> bool:
    """Aralıksız başarısız kontroller bu tarihten önce mi başladı? Mac kapalıyken geçen günler tek başına yetmez."""
    earlier = db.execute(
        select(CheckRun.result, CheckRun.started_at)
        .where(CheckRun.service_id == run.service_id, CheckRun.id < run.id, CheckRun.result.is_not(None))
        .order_by(CheckRun.id.desc())
        .limit(40)
    )
    streak = [started for result, started in takewhile(lambda row: row[0] == CheckResult.FAILED, earlier)]
    return len(streak) >= UNREAD_CHECKS - 1 and streak[-1] <= since


def _read_since(db: Session, service: Service, since: datetime) -> bool:
    """Servisin fiyatı bu tarihten sonra en az bir kez başarıyla okundu mu?"""
    return db.scalar(
        select(CheckRun.id).where(
            CheckRun.service_id == service.id,
            CheckRun.finished_at >= since,
            CheckRun.result.is_not(None),
            CheckRun.result != CheckResult.FAILED,
        ).limit(1)
    ) is not None


def is_new_situation(db: Session, outcome: CheckOutcome) -> bool:
    """Admin'e bildirilecek yeni bir durum var mı? (Aynı durum her kontrolde tekrar bildirilmez.)"""
    run = outcome.run
    if any(check.previous is not None for _, check in outcome.found):
        return True  # yeni eklenen paketin ilk fiyatı zam değildir, e-posta gitmez; yönetim panelinde bekler
    if run.result == CheckResult.UNCHANGED or outcome.quiet:
        return False
    previous = db.scalars(
        select(CheckRun)
        .where(CheckRun.service_id == run.service_id, CheckRun.id < run.id, CheckRun.result.is_not(None))
        .order_by(CheckRun.id.desc())
        .limit(1)
    ).first()
    if previous is not None and MAIL_FAILED in (previous.message or ""):
        return True  # önceki bildirim gitmemişti
    if run.result != CheckResult.FAILED:
        return False  # fiyat zaten onay bekliyor (o zaman bildirildi)
    return previous is None or previous.result != CheckResult.FAILED or _mailable(previous.message) != _mailable(run.message)


def _change_line(label: str, check: PlanCheck) -> str:
    """'Standart (aylık): 389,99 ₺ → 429,99 ₺ (+%10,3)'; yayında fiyat yoksa sadece okunan tutar."""
    amount = format_money(check.result.amount, check.result.currency)
    if check.previous is None:
        return f"{label}: {amount} (ilk fiyat, sitede henüz yok)"
    return f"{label}: {format_money(check.previous, check.spec.currency)} → {amount} ({format_pct(check.change_pct)})"


def _when(moment: datetime) -> str:
    return to_istanbul(moment).strftime("%d.%m.%Y %H:%M")


def _original(copy_url: str) -> str:
    """https://web.archive.org/web/<an>/<adres> → <adres>"""
    return copy_url.split("/", 5)[5]


def _price_email(service: Service, outcome: CheckOutcome, site: str) -> tuple[str, str]:
    """Yeni fiyat bulununca giden e-posta: ne değişti, nerede görüldü, nasıl yayınlanır."""
    verdicts = {check.verdict for _, check in outcome.found}
    copies = {outcome.copies[p.source_url] for p in outcome.created if p.source_url in outcome.copies}
    rises = {check.result.amount > check.previous for _, check in outcome.found if check.previous is not None}
    tag, headline = {
        frozenset({True}): ("Zam", f"{service.name} zam yaptı."),
        frozenset({False}): ("Fiyat düştü", f"{service.name} fiyatı düştü."),
        frozenset(): ("Yeni fiyat", f"{service.name} için ilk kez fiyat okundu."),
    }.get(frozenset(rises), ("Fiyat değişti", f"{service.name} fiyatları değişti: artan da var, düşen de."))
    if Verdict.SUSPICIOUS in verdicts:
        headline += " Değişiklik alışılmadık; onaylamadan önce resmi sayfaya kendin de bak."
    lines = [_change_line(label, check) for label, check in outcome.found]
    subject = f"[{tag}] {service.name} — {lines[0]}" + (f" ve {len(lines) - 1} paket daha" if len(lines) > 1 else "")
    if outcome.first_seen is not None:
        headline += (f" Aynı fiyat iki ayrı kontrolde görüldü: {_when(outcome.first_seen)} ve {_when(outcome.run.started_at)}.")
    if copies:
        days = ", ".join(format_date(to_istanbul(taken).date()) for taken in sorted(copies))
        headline += (f" Site programlara kapalı olduğu için fiyat, sayfanın {days} tarihli kopyasından okundu. "
                     f"Onaylamadan önce resmi sayfayı tarayıcıda aç ve bak: {service.official_url}")
    sources = dict.fromkeys(point.source_url for point in outcome.created)
    body = (
        f"{headline}\n\n" + "\n".join(f"- {line}" for line in lines)
        + "\n\nResmi sayfa:\n" + "\n".join(sources)
        + f"\n\nSitede yayınlamak için onayla:\n{site}/yonetim\n\n"
        "Sen onaylayana kadar sitede eski fiyat görünür."
    )
    if outcome.run.result == CheckResult.FAILED:
        body += f"\n\nBu kontrolde okunamayan paketler de var:\n{_mailable(outcome.run.message)}"
    return subject, body


def notify_admin(service: Service, outcome: CheckOutcome) -> bool:
    """E-posta gönderildiyse (veya adres tanımlı değilse) True; gönderilemediyse False."""
    run = outcome.run
    to = get_settings().admin_notify_email
    if not to:
        logger.warning("ADMIN_NOTIFY_EMAIL tanımlı değil; %s kontrol bildirimi gönderilmedi.", service.slug)
        return True
    site = get_settings().site_url.rstrip("/")
    if outcome.found:
        return try_send_email(to, *_price_email(service, outcome, site))
    label = RESULT_LABELS[run.result]
    body = (
        f"Servis: {service.name}\n"
        f"Kontrol: {_when(run.started_at)} (İstanbul), tetikleyen: {run.trigger.value}\n"
        f"Sonuç: {label}\n\n"
        f"{_mailable(run.message)}\n\n"
        f"Onay bekleyenler: {site}/yonetim\n"
        f"Kaynak sağlığı: {site}/yonetim/kaynaklar\n\n"
        "Fiyatlar sen onaylamadan sitede yayınlanmaz."
    )
    return try_send_email(to, f"[Fiyat kontrolü] {service.name}: {label}", body)


# ---------- Kaynak sağlığı (admin ekranı) ----------


@dataclass(frozen=True)
class HealthRow:
    service: Service
    last_run: CheckRun | None
    has_fetcher: bool
    pending_count: int

    @property
    def mode(self) -> str:
        if self.service.check_mode == CheckMode.MANUAL:
            return "Elle kontrol"
        if not self.has_fetcher:
            return "Okuyucu yok"
        return "Otomatik"

    @property
    def status(self) -> str:
        """ok / pending / failed / none — ekrandaki işaret için."""
        if self.last_run is not None and self.last_run.result == CheckResult.FAILED:
            return "failed"
        if self.pending_count:
            return "pending"
        if self.last_run is None or self.last_run.result is None:
            return "none"
        return "ok"


_STATUS_ORDER = {"failed": 0, "pending": 1, "none": 2, "ok": 3}


def source_health(db: Session) -> list[HealthRow]:
    """Aktif servislerin son kontrol durumu; başarısızlar en üstte."""
    services = db.scalars(select(Service).where(Service.is_active.is_(True))).all()
    latest_ids = dict(
        db.execute(select(CheckRun.service_id, func.max(CheckRun.id)).group_by(CheckRun.service_id)).all()
    )
    runs = {r.service_id: r for r in db.scalars(select(CheckRun).where(CheckRun.id.in_(latest_ids.values())))} if latest_ids else {}
    pending = dict(
        db.execute(
            select(Plan.service_id, func.count(PricePoint.id))
            .join(PricePoint, PricePoint.plan_id == Plan.id)
            .where(PricePoint.status == PriceStatus.PENDING)
            .group_by(Plan.service_id)
        ).all()
    )
    rows = [
        HealthRow(s, runs.get(s.id), get_fetcher(s.slug) is not None, pending.get(s.id, 0)) for s in services
    ]
    rows.sort(key=lambda r: (_STATUS_ORDER[r.status], r.mode == "Okuyucu yok", turkish_sort_key(r.service.name)))
    return rows
