"""Kontrol ve onay akışı: okuyucu sonucu → check_runs, onay bekleyen fiyat, admin bildirimi, kaynak sağlığı."""

import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.evidence import find, read_text
from app.config import get_settings
from app.email.sender import ConsoleBackend, EmailError, EmailMessage, mask_email, memory_outbox
from app.fetchers import FETCHERS, get_fetcher
from app.fetchers.base import PageClient
from app.fetchers.spotify import SpotifyFetcher
from app.models import CheckRun, Plan, PricePoint, Service
from app.models.enums import CheckMode, CheckResult, CheckTrigger, PriceStatus, SourceType
from app.services.checks import MAIL_FAILED, CheckSkipped, check_service, plan_for_spec, source_health
from app.services.pricing import last_check_time, last_copy_day
from scripts import run_checks
from tests.factories import make_service
from tests.seeding import seed_with_dates
from tests.test_admin import admin, client, clock, fresh_limiter, login, totp_key  # noqa: F401 (fixture'lar)
from tests.test_fetchers import COPY_STAMP, FakeSite, copy_list, fixture, fixture_pages, fixture_responses, fixture_urls

T = datetime(2026, 12, 8, 6, 0, tzinfo=UTC)  # İstanbul 09:00
FIRST = T - timedelta(hours=15)  # bir önceki kontrol: İstanbul 7 Aralık 18:00
DAY_BEFORE = T - timedelta(hours=24)  # düşüş ve çok büyük artış iki ayrı günde görülmeden bildirilmez
SPOTIFY_URL = SpotifyFetcher.url
M365 = ((200, fixture("microsoft365.html")), (200, fixture("microsoft365_basic.html")))


@pytest.fixture(autouse=True)
def memory_email(monkeypatch):
    monkeypatch.setattr(get_settings(), "email_backend", "memory")
    monkeypatch.setattr(get_settings(), "admin_notify_email", "ornek.admin@gmail.com")
    memory_outbox().clear()
    yield memory_outbox()
    memory_outbox().clear()


@pytest.fixture(autouse=True)
def evidence_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.checks.EVIDENCE_DIR", tmp_path)
    monkeypatch.setattr("app.fetchers.base.EVIDENCE_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def seeded(db: Session) -> Session:
    seed_with_dates(db)
    db.flush()
    return db


def service(db: Session, slug: str) -> Service:
    return db.scalars(select(Service).where(Service.slug == slug)).one()


def run(db: Session, slug: str, body: str | tuple, trigger=CheckTrigger.SCHEDULE, at: datetime = T):
    response = body if isinstance(body, tuple) else (200, body)
    return check_service(db, service(db, slug), trigger, FakeSite([response]).client([]), clock=lambda: at)


def run_pages(db: Session, slug: str, *responses: tuple, at: datetime = T):
    """Çok sayfalı okuyucu: yanıtlar fetcher.urls sırasıyla."""
    return check_service(db, service(db, slug), CheckTrigger.SCHEDULE, FakeSite(responses).client([]), clock=lambda: at)


def run_twice(db: Session, slug: str, *responses, first_at: datetime = FIRST):
    """Aynı sayfa iki ayrı kontrolde: farklı fiyat ancak ikincisinde onaya düşer."""
    pages = [r if isinstance(r, tuple) else (200, r) for r in responses]
    first = run_pages(db, slug, *pages, at=first_at)
    assert first.created == []
    return run_pages(db, slug, *pages)


def prices(db: Session, slug: str, status: PriceStatus) -> list[PricePoint]:
    return list(db.scalars(
        select(PricePoint).join(Plan).join(Service).where(Service.slug == slug, PricePoint.status == status)
    ))


def count(db: Session, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


# ---------- Sonuçlar ----------


def test_unchanged_only_records_check_run(seeded, memory_email):
    before = count(seeded, PricePoint)
    outcome = run_pages(seeded, "microsoft-365", *M365)
    assert outcome.run.result == CheckResult.UNCHANGED
    assert outcome.run.started_at == T and outcome.run.finished_at == T
    assert outcome.run.trigger == CheckTrigger.SCHEDULE
    assert outcome.created == [] and count(seeded, PricePoint) == before
    assert "Tüm fiyatlar yayındakiyle aynı" in outcome.run.message
    assert memory_email == []  # değişiklik yoksa e-posta yok


def test_changed_price_goes_to_pending_with_source_and_evidence(seeded, memory_email, evidence_dir):
    html = fixture("spotify.html").replace("₺159 / ay", "₺179 / ay")
    outcome = run(seeded, "spotify", html)

    assert outcome.run.result == CheckResult.CHANGED
    [point] = outcome.created  # Bireysel/Öğrenci/Aile zaten seed'den aynı tutarda onay bekliyor
    assert point.status == PriceStatus.PENDING and point.amount == Decimal("179.00")
    assert point.plan.name == "Duo"
    assert point.source_type == SourceType.OFFICIAL_PAGE and point.source_url == SPOTIFY_URL
    assert point.effective_from is None and point.approved_by is None
    assert point.evidence_path and find(evidence_dir, point.evidence_path)
    assert "Otomatik kontrol (schedule)" in point.note and "Duo: ₺179 / ay" in point.note
    assert "Duo (aylık): yeni fiyat 179,00 ₺ onaya düştü." in outcome.run.message
    assert "Bireysel (aylık): 115,00 ₺ zaten onay bekliyor; resmi kaynak ve kanıt eklendi." in outcome.run.message

    assert memory_email == []  # yeni eklenen paketin ilk fiyatı zam değildir


def test_sourceless_pending_gets_source_and_evidence(seeded, evidence_dir):
    point = next(p for p in prices(seeded, "netflix", PriceStatus.PENDING) if p.plan.name == "Temel")
    assert point.source_url is None and point.evidence_path is None  # seed kaydı
    outcome = run(seeded, "netflix", fixture("netflix.html"))

    assert outcome.created == []  # yeni kayıt açılmadı
    seeded.refresh(point)
    assert point.status == PriceStatus.PENDING and point.amount == Decimal("259.99")
    assert point.source_url == "https://help.netflix.com/tr/node/24926"
    assert point.source_type == SourceType.OFFICIAL_PAGE
    assert find(evidence_dir, point.evidence_path)
    assert "Resmi sayfada aynı tutar görüldü" in point.note and "Temel plan: Ayda 259,99 TL" in point.note

    # Kaynağı olan kayıt bir daha değiştirilmez
    first_evidence, first_note = point.evidence_path, point.note
    second = run(seeded, "netflix", fixture("netflix.html"))
    seeded.refresh(point)
    assert point.evidence_path == first_evidence and point.note == first_note
    assert "Temel (aylık): 259,99 ₺ zaten onay bekliyor." in second.run.message


def test_skipped_campaign_plan_does_not_fail_check(seeded, memory_email):
    # Sözleşme sayfasında da Reklamlı Temel aylık satırı yoksa kampanyalı kart atlanır
    contract = fixture("hbomax_contract.html").replace("Reklamlı Temel (aylık)", "Başka plan (aylık)")
    outcome = run_pages(seeded, "hbo-max", (200, fixture("hbomax.html")), (200, contract))
    assert outcome.run.result == CheckResult.CHANGED  # Standart/Özel okundu; kampanyalı paket hata sayılmaz
    assert "Reklamlı Temel (aylık): Kartta kampanya/indirim var; kalıcı fiyat okunmadı." in outcome.run.message
    assert {p.plan.name for p in outcome.created if p.plan.period == "monthly"} == {"Standart", "Özel (4K)"}
    # Sayfa yapısı bozulup paket hiç bulunamazsa yine başarısız
    broken = fixture("hbomax.html").replace('aria-label="Standart" aria-level="3"', 'aria-label="X" aria-level="3"')
    broken = broken.replace(">Standart</span>", ">X</span>")
    assert run_pages(seeded, "hbo-max", (200, broken), (200, contract)).run.result == CheckResult.FAILED


def test_optional_page_failure_keeps_other_prices(seeded):
    outcome = run_pages(seeded, "notion", (200, fixture("notion_app_store.html")), (404, "yok"))
    assert {p.plan.channel.value for p in outcome.created} == {"app_store"} and len(outcome.created) == 4
    assert outcome.run.result == CheckResult.FAILED and "Ek sayfa okunamadı: https://www.notion.com/pricing" in outcome.run.message
    assert service(seeded, "notion").check_mode == CheckMode.AUTO


def test_optional_page_that_blocks_is_not_requested_again_for_30_days(seeded):
    store = (200, fixture("notion_app_store.html"))
    web = (200, fixture("notion_pricing.html"))
    first = run_pages(seeded, "notion", store, (403, "engel"))
    assert "Ek sayfa engelledi" in first.run.message and service(seeded, "notion").check_mode == CheckMode.AUTO
    seeded.flush()

    site = FakeSite([store, web])
    second = check_service(seeded, service(seeded, "notion"), CheckTrigger.SCHEDULE, site.client([]), clock=lambda: T + timedelta(days=29))
    assert [r.url.host for r in site.page_requests()] == ["apps.apple.com"]
    assert second.run.result == CheckResult.UNCHANGED or second.run.result == CheckResult.CHANGED
    assert "elle kontrol gerekli" in second.run.message
    seeded.flush()

    site = FakeSite([store, web])
    check_service(seeded, service(seeded, "notion"), CheckTrigger.SCHEDULE, site.client([]), clock=lambda: T + timedelta(days=31))
    assert len(site.page_requests()) == 2


def test_source_link_is_the_readable_page(seeded):
    outcome = run_pages(seeded, "fizy", (200, fixture("fizy_app_store.html")), (200, fixture("fizy_texts.json")))
    links = {p.plan.name: p.source_url for p in outcome.created if p.plan.channel.value == "web"}
    assert set(links.values()) == {"https://fizy.com/premium.html"} and set(links) == {"Bireysel", "Duo", "Aile", "Öğrenci"}


def test_same_change_is_not_queued_twice(seeded):
    html = fixture("spotify.html").replace("₺159 / ay", "₺179 / ay")
    run(seeded, "spotify", html)
    second = run(seeded, "spotify", html)
    assert second.created == []
    assert len([p for p in prices(seeded, "spotify", PriceStatus.PENDING) if p.amount == Decimal("179.00")]) == 1
    assert count(seeded, CheckRun) == 2  # her kontrol yine de kaydedilir


def test_change_against_approved_price(seeded):
    html = fixture("microsoft365.html").replace("₺329,99/ay", "₺379,99/ay")
    outcome = run_twice(seeded, "microsoft-365", html, M365[1])
    [point] = outcome.created
    assert point.observed_at == FIRST  # tarih, fiyatın ilk görüldüğü kontroldür
    assert point.amount == Decimal("379.99") and point.status == PriceStatus.PENDING
    assert "yayındaki 329,99 ₺ → okunan 379,99 ₺" in point.note
    # Yayındaki onaylı fiyat değişmedi
    approved = [p.amount for p in prices(seeded, "microsoft-365", PriceStatus.APPROVED)]
    assert Decimal("329.99") in approved and Decimal("379.99") not in approved


def test_price_increase_email_shows_old_and_new_price(seeded, memory_email):
    html = fixture("icloud_plus.html").replace(">49,99 TL<", ">59,99 TL<").replace("169,99 TL", "199,99 TL")
    run_twice(seeded, "icloud-plus", html)
    [mail] = memory_email  # iki paket, tek e-posta; ilk kontrolde e-posta gitmez
    assert "iki ayrı kontrolde görüldü: 07.12.2026 18:00 ve 08.12.2026 09:00" in mail.body
    assert mail.subject.startswith("[Zam] iCloud+ — ") and mail.subject.endswith("ve 1 paket daha")
    assert "zam yaptı" in mail.body
    assert "49,99 ₺ → 59,99 ₺ (+%20,0)" in mail.body and "169,99 ₺ → 199,99 ₺ (+%17,6)" in mail.body
    assert "/yonetim" in mail.body and "https://support.apple.com" in mail.body


# ---------- Fiyat kesinleşmeden "zam" denmez ----------


def icloud_page(price: str) -> str:
    html = fixture("icloud_plus.html")
    return html.replace(">49,99 TL<", f">{price} TL<")


def test_price_seen_only_once_is_not_reported(seeded, memory_email):
    """23 Aralık 2026: App Store Duolingo fiyatını bir kez yanlış gösterdi, "zam yaptı" diye e-posta gitti."""
    odd = run(seeded, "icloud-plus", icloud_page("59,99"), at=FIRST)
    assert odd.created == [] and "Bir kez görüldü, sonraki kontrolde doğrulanacak: 50 GB (aylık): 59,99 ₺" in odd.run.message
    back = run(seeded, "icloud-plus", icloud_page("49,99"))
    assert back.run.result == CheckResult.UNCHANGED and memory_email == []
    # Sonra yine çıkarsa sayım baştan başlar
    assert run(seeded, "icloud-plus", icloud_page("59,99"), at=T + timedelta(hours=9)).created == []
    assert memory_email == []
    assert len(run(seeded, "icloud-plus", icloud_page("59,99"), at=T + timedelta(hours=24)).created) == 1
    assert len(memory_email) == 1


def test_second_look_must_be_hours_later_and_show_the_same_price(seeded, memory_email):
    run(seeded, "icloud-plus", icloud_page("59,99"), at=T)
    assert run(seeded, "icloud-plus", icloud_page("59,99"), at=T + timedelta(minutes=10)).created == []
    assert run(seeded, "icloud-plus", icloud_page("64,99"), at=T + timedelta(hours=9)).created == []  # başka fiyat
    run(seeded, "icloud-plus", (404, "yok"), at=T + timedelta(hours=10))  # okunamayan kontrol sayımı bozmaz
    [point] = run(seeded, "icloud-plus", icloud_page("64,99"), at=T + timedelta(hours=24)).created
    assert point.amount == Decimal("64.99") and point.observed_at == T + timedelta(hours=9)


def test_failure_email_does_not_mention_the_unconfirmed_price(seeded, memory_email):
    for hours in (0, 24, 48):
        run_pages(seeded, "microsoft-365", M365[0], (404, "yok"), at=T + timedelta(hours=hours))
    memory_email.clear()
    run_pages(seeded, "microsoft-365", (200, M365[0][1].replace("₺329,99/ay", "₺379,99/ay")), (503, "bakım"), (503, "bakım"),
              (503, "bakım"), at=T + timedelta(hours=57))
    [mail] = memory_email
    assert "Ek sayfa okunamadı" in mail.body and "379,99" not in mail.body


# ---------- Arşiv kopyasından okunan fiyat ----------


HB = "https://www.hepsiburada.com/premium"


def approve_hepsiburada(db: Session, seen: datetime):
    for spec, amount in zip(get_fetcher("hepsiburada-premium").plans, ("69.90", "539.00"), strict=True):
        plan = plan_for_spec(db, service(db, "hepsiburada-premium"), spec)
        db.execute(delete(PricePoint).where(PricePoint.plan_id == plan.id))
        db.add(PricePoint(plan=plan, amount=Decimal(amount), currency=spec.currency, effective_from=date(2026, 2, 23), observed_at=seen,
                          status=PriceStatus.APPROVED, source_type=SourceType.ARCHIVE, source_url=HB, approved_by="test", approved_at=T))
    db.flush()


def test_package_left_out_of_a_changing_list_is_reported_only_after_a_week(seeded, memory_email):
    label = "Kişisel (yıllık) · App Store"
    run(seeded, "adguard", fixture("adguard_app_store.html"))
    memory_email.clear()
    rotated = [(200, fixture("adguard_rotated.html"))] * 2  # ana sayfa ve Türkçe görünümü
    outcome = run_pages(seeded, "adguard", *rotated, at=T + timedelta(hours=9))
    assert outcome.run.result == CheckResult.CHANGED and outcome.created == []  # diğer üçü hâlâ onay bekliyor
    assert f"{label}: App Store bu açılışta paketi listelemedi" in outcome.run.message and memory_email == []

    for day in (3, 6):
        run_pages(seeded, "adguard", *rotated, at=T + timedelta(days=day))
    assert memory_email == []
    late = run_pages(seeded, "adguard", *rotated, at=T + timedelta(days=8))
    assert late.run.result == CheckResult.FAILED and len(memory_email) == 1
    assert f"{label}: en az 7 gündür listede yok" in memory_email[0].body


def test_archived_price_email_says_where_it_was_seen(seeded, memory_email):
    approve_hepsiburada(seeded, T - timedelta(days=60))
    page = fixture("hepsiburada_premium.html").replace("69,90 TL", "89,90 TL")
    outcome = run_twice(seeded, "hepsiburada-premium", copy_list(HB), page)
    [point] = outcome.created
    assert point.source_url == f"https://web.archive.org/web/{COPY_STAMP}/{HB}" and point.source_type == SourceType.ARCHIVE
    assert point.observed_at == datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    [mail] = memory_email
    assert mail.subject.startswith("[Zam] Hepsiburada Premium")
    assert "30 Kas 2026 tarihli kopyasından" in mail.body and HB in mail.body


def test_copy_older_than_the_published_price_changes_nothing(seeded, memory_email):
    approve_hepsiburada(seeded, T)  # yayındaki fiyat kopyadan sonra görüldü
    page = fixture("hepsiburada_premium.html").replace("69,90 TL", "49,90 TL")
    for at in (FIRST, T):
        outcome = run_pages(seeded, "hepsiburada-premium", copy_list(HB), (200, page), at=at)
        assert outcome.created == [] and outcome.run.result == CheckResult.UNCHANGED
    assert "arşiv kopyası yayındaki fiyattan eski" in outcome.run.message and memory_email == []


def test_archive_outage_is_reported_only_after_a_week(seeded, memory_email):
    approve_hepsiburada(seeded, T - timedelta(days=60))
    assert run_pages(seeded, "hepsiburada-premium", *fixture_responses("hepsiburada-premium")).run.result == CheckResult.UNCHANGED
    assert last_copy_day(seeded, service(seeded, "hepsiburada-premium").id) == "30 Kas 2026"
    run_pages(seeded, "hepsiburada-premium", *[(429, "yavaş")] * 2, at=T + timedelta(days=2))
    assert memory_email == [] and service(seeded, "hepsiburada-premium").check_mode == CheckMode.AUTO
    run_pages(seeded, "hepsiburada-premium", *[(429, "yavaş")] * 2, at=T + timedelta(days=9))
    assert len(memory_email) == 1 and "elle bakılmalı" in memory_email[0].body


def test_grok_rise_is_caught_from_the_official_page(seeded, memory_email):
    """Grok'un TL fiyatı 24 Aralık 2026'dan beri kendiliğinden okunuyor."""
    svc = service(seeded, "grok")
    for spec in get_fetcher("grok").plans:
        amount = {"Plus-monthly": "329.99"}.get(spec.key) or next(
            r.amount for r in get_fetcher("grok").parse(fixture("grok_plans.html"), "https://grok.com/plans") if r.plan_key == spec.key)
        plan = plan_for_spec(seeded, svc, spec)
        seeded.execute(delete(PricePoint).where(PricePoint.plan_id == plan.id))
        seeded.add(PricePoint(plan=plan, amount=Decimal(amount), currency=spec.currency, effective_from=date(2026, 1, 1),
                              observed_at=T - timedelta(days=90), status=PriceStatus.APPROVED, source_type=SourceType.OFFICIAL_PAGE,
                              source_url="https://grok.com/plans", approved_by="test", approved_at=T))
    seeded.flush()
    [point] = run_twice(seeded, "grok", fixture("grok_plans.html")).created
    [mail] = memory_email
    assert point.amount == Decimal("379.99") and mail.subject == "[Zam] Grok (X Premium) — Plus (aylık): 329,99 ₺ → 379,99 ₺ (+%15,2)"


def test_email_failure_does_not_lose_the_price(seeded, monkeypatch):
    attempts = []

    def broken(*args):
        attempts.append(args)
        raise EmailError("Resend'e ulaşılamadı")

    monkeypatch.setattr("app.email.sender.send_email", broken)
    outcome = run_twice(seeded, "icloud-plus", fixture("icloud_plus.html").replace(">49,99 TL<", ">59,99 TL<"))
    assert outcome.run.result == CheckResult.CHANGED and len(outcome.created) == 1
    assert len(attempts) == 1 and MAIL_FAILED in outcome.run.message


def test_unsent_price_email_is_retried_until_it_goes(seeded, monkeypatch, memory_email):
    import app.email.sender as sender

    html = fixture("icloud_plus.html").replace(">49,99 TL<", ">59,99 TL<")
    with monkeypatch.context() as m:
        m.setattr(sender, "send_email", lambda *a: (_ for _ in ()).throw(EmailError("bağlantı yok")))
        run_twice(seeded, "icloud-plus", html)
        assert MAIL_FAILED in run(seeded, "icloud-plus", html).run.message  # yine gitmedi: unutulmaz
    assert memory_email == []
    outcome = run(seeded, "icloud-plus", html)
    assert outcome.created == [] and MAIL_FAILED not in outcome.run.message
    [mail] = memory_email
    assert "iCloud+" in mail.subject and "59,99 ₺ zaten onay bekliyor" in mail.body
    run(seeded, "icloud-plus", html)
    assert len(memory_email) == 1  # gittikten sonra tekrarlanmaz


# ---------- Her serviste, her pakette zam yakalanıyor mu? ----------


@pytest.mark.parametrize("slug", sorted(s for s, f in FETCHERS.items() if f.plans))
def test_every_plan_increase_is_caught_and_reported(seeded, memory_email, slug):
    fetcher = get_fetcher(slug)
    svc = service(seeded, slug)
    pages = fixture_pages(slug)
    on_page = {r.plan_key: r.amount for r in get_fetcher(slug).parse_pages(list(zip(fixture_urls(slug), pages, strict=True)))}
    assert set(on_page) == {s.key for s in fetcher.plans}  # hiçbir paket gözden kaçmaz
    plans = {s.key: plan_for_spec(seeded, svc, s) for s in fetcher.plans}

    # %25 zam; sonra 1 lira → 2 lira: %60'tan büyük olduğu için iki ayrı günde görülünce bildirilir
    for factor, result, first, warned in (("1.25", CheckResult.CHANGED, FIRST, False), ("2", CheckResult.SUSPICIOUS, DAY_BEFORE, True)):
        memory_email.clear()
        seeded.execute(delete(PricePoint).where(PricePoint.plan_id.in_([p.id for p in plans.values()])))
        for spec in fetcher.plans:
            seeded.add(PricePoint(
                plan=plans[spec.key], amount=(on_page[spec.key] / Decimal(factor)).quantize(Decimal("0.01")),
                currency=spec.currency, effective_from=date(2026, 1, 1), observed_at=T - timedelta(days=300),
                status=PriceStatus.APPROVED, source_type=SourceType.OFFICIAL_PAGE, source_url=fetcher.url,
                approved_by="test", approved_at=T,
            ))
        seeded.execute(delete(CheckRun))
        seeded.flush()
        seeded.expire_all()

        assert run_pages(seeded, slug, *fixture_responses(slug), at=first).created == [] and memory_email == []
        outcome = run_pages(seeded, slug, *fixture_responses(slug))

        assert outcome.run.result == result, outcome.run.message
        assert {p.plan_id: p.amount for p in outcome.created} == {plans[k].id: v for k, v in on_page.items()}
        assert all(p.status == PriceStatus.PENDING for p in outcome.created)
        [mail] = memory_email
        assert mail.subject.startswith("[Zam] ") and svc.name in mail.subject and ("alışılmadık" in mail.body) == warned
        assert mail.body.count(" → ") == len(fetcher.plans)


def test_duolingo_missing_from_rotating_list_is_reported_only_after_a_week(seeded, memory_email):
    def check(name, when):
        site = FakeSite([(200, fixture(name))] * 3)  # iPhone ve iPad sayfası, gerekirse Türkçe görünüm
        return check_service(seeded, service(seeded, "duolingo"), CheckTrigger.SCHEDULE, site.client([]), clock=lambda: when)

    assert check("duolingo_app_store.html", T).created and memory_email == []
    first = check("duolingo_rotated.html", T + timedelta(hours=10))
    assert first.run.result == CheckResult.FAILED and memory_email == []  # "Son kontrol" ilerlemez, e-posta da gitmez
    check("duolingo_rotated.html", T + timedelta(days=8))
    assert len(memory_email) == 1 and "elle bakılmalı" in memory_email[0].body
    check("duolingo_rotated.html", T + timedelta(days=9))
    assert len(memory_email) == 1


def test_suspicious_price_is_queued_with_warning(seeded, memory_email):
    html = fixture("icloud_plus.html").replace(">49,99 TL<", ">19,99 TL<")  # düşüş (549,99'u değiştirmeden)
    assert run(seeded, "icloud-plus", html, at=DAY_BEFORE).created == []
    assert run(seeded, "icloud-plus", html, at=FIRST).created == [] and memory_email == []  # aynı gün ikinci kez: yetmez
    outcome = run(seeded, "icloud-plus", html)
    assert outcome.run.result == CheckResult.SUSPICIOUS
    [point] = outcome.created
    assert point.amount == Decimal("19.99") and point.note.startswith("ŞÜPHELİ: Fiyat düşmüş görünüyor.")
    [mail] = memory_email
    assert mail.subject.startswith("[Fiyat düştü] iCloud+") and "alışılmadık" in mail.body and "zam yaptı" not in mail.body


def test_big_increase_is_suspicious(seeded):
    html = fixture("icloud_plus.html").replace("169,99 TL", "299,99 TL")  # %76
    outcome = run_twice(seeded, "icloud-plus", html, first_at=DAY_BEFORE)
    assert outcome.run.result == CheckResult.SUSPICIOUS
    assert "%60'tan büyük artış" in outcome.created[0].note


def test_unreadable_page_fails_without_guessing(seeded, memory_email):
    before = {p.id: p.amount for p in prices(seeded, "icloud-plus", PriceStatus.APPROVED)}
    outcome = run(seeded, "icloud-plus", "<html><body>Bakım çalışması</body></html>")
    assert outcome.run.result == CheckResult.FAILED and outcome.created == []
    assert "Okunamadı" in outcome.run.message and "Yayındaki fiyatlar aynen kaldı" in outcome.run.message
    assert {p.id: p.amount for p in prices(seeded, "icloud-plus", PriceStatus.APPROVED)} == before
    assert memory_email == []  # tek başarısız okuma bildirilmez


def test_unreadable_service_is_reported_after_two_days(seeded, memory_email):
    """Ara sıra okunamayan sayfa için e-posta gitmez; uzun sürerse sessiz kalınmaz."""
    bad = "<html><body>Bakım çalışması</body></html>"
    run(seeded, "icloud-plus", fixture("icloud_plus.html"))
    for hours in (9, 24, 33):
        run(seeded, "icloud-plus", bad, at=T + timedelta(hours=hours))
    assert memory_email == []
    run(seeded, "icloud-plus", bad, at=T + timedelta(hours=57))
    [mail] = memory_email
    assert mail.subject == "[Fiyat kontrolü] iCloud+: Kontrol başarısız" and "2 günden uzun süredir" in mail.body
    run(seeded, "icloud-plus", bad, at=T + timedelta(hours=72))
    assert len(memory_email) == 1  # aynı durum yeniden yazılmaz


def test_mac_that_was_off_for_days_does_not_report_the_first_failure(seeded, memory_email):
    run(seeded, "icloud-plus", fixture("icloud_plus.html"))
    for hours in (240, 249, 264):
        run(seeded, "icloud-plus", "<html></html>", at=T + timedelta(hours=hours))
    assert memory_email == []


def test_missing_plan_on_page_is_failed(seeded):
    html = fixture("spotify.html").replace("Sonra ayda ₺60</p>", "Öğrencilere özel</p>")
    outcome = run(seeded, "spotify", html)
    assert outcome.run.result == CheckResult.FAILED
    assert "Öğrenci (aylık): Paket sayfada bulunamadı. Tahmin edilmedi." in outcome.run.message


def test_blocked_site_switches_service_to_manual(seeded, memory_email):
    outcome = run(seeded, "spotify", (403, "Access Denied"))
    assert outcome.run.result == CheckResult.FAILED
    assert service(seeded, "spotify").check_mode == CheckMode.MANUAL
    assert "elle kontrol moduna alındı" in outcome.run.message
    assert "elle kontrol moduna alındı" in memory_email[0].body
    with pytest.raises(CheckSkipped, match="elle kontrol"):
        run(seeded, "spotify", fixture("spotify.html"))


def test_slow_down_answer_keeps_service_automatic_and_quiet(seeded, memory_email):
    run(seeded, "spotify", fixture("spotify.html"))
    memory_email.clear()
    outcome = run_pages(seeded, "spotify", *[(429, "yavaş")] * 2, at=T + timedelta(hours=9))
    assert outcome.run.result == CheckResult.FAILED and memory_email == []
    assert service(seeded, "spotify").check_mode == CheckMode.AUTO
    run_pages(seeded, "spotify", *[(429, "yavaş")] * 2, at=T + timedelta(days=8))
    assert len(memory_email) == 1 and "elle bakılmalı" in memory_email[0].body  # bir hafta okunamazsa haber verilir


def test_optional_page_asking_to_slow_down_does_not_fail_the_service(seeded, memory_email):
    outcome = run_pages(seeded, "notion", (200, fixture("notion_app_store.html")), *[(429, "yavaş")] * 2)
    assert outcome.run.result != CheckResult.FAILED and "sonraki kontrolde okunacak" in outcome.run.message
    assert "Ek sayfa engelledi" not in outcome.run.message


def test_robots_disallow_switches_service_to_manual(seeded, memory_email):
    site = FakeSite([], robots=(200, "User-agent: *\nDisallow: /\n"))
    outcome = check_service(seeded, service(seeded, "spotify"), CheckTrigger.SCHEDULE, site.client([]), clock=lambda: T)
    assert outcome.run.result == CheckResult.FAILED and "robots.txt" in outcome.run.message
    assert site.page_requests() == []  # yasaklı sayfa hiç istenmedi
    assert service(seeded, "spotify").check_mode == CheckMode.MANUAL
    assert "elle kontrol moduna alındı" in memory_email[0].body


def test_no_internet_keeps_service_automatic(seeded, memory_email):
    def offline(request):
        raise httpx.ConnectError("ağ yok")

    client = PageClient(client=httpx.Client(transport=httpx.MockTransport(offline)), sleep=lambda _: None)
    outcome = check_service(seeded, service(seeded, "spotify"), CheckTrigger.SCHEDULE, client, clock=lambda: T)
    assert outcome.run.result == CheckResult.FAILED
    assert service(seeded, "spotify").check_mode == CheckMode.AUTO  # geçici hata: elle kontrole alınmaz


def test_services_that_cannot_be_checked_are_skipped(seeded):
    with pytest.raises(CheckSkipped, match="okuyucu yok"):
        run(seeded, make_service(seeded, "Okuyucusuz", slug="okuyucusuz").slug, "")
    service(seeded, "icloud-plus").is_active = False
    with pytest.raises(CheckSkipped, match="pasif"):
        run(seeded, "icloud-plus", "")
    assert count(seeded, CheckRun) == 0


def test_plan_missing_in_database_is_reported(seeded):
    plan = seeded.scalars(select(Plan).join(Service).where(Service.slug == "spotify", Plan.name == "Aile")).one()
    plan.name = "Aile (eski)"
    seeded.flush()
    outcome = run(seeded, "spotify", fixture("spotify.html"))
    assert outcome.run.result == CheckResult.FAILED
    assert "Aile (aylık): veritabanında bu paket yok" in outcome.run.message


def test_fetchers_never_approve(seeded):
    approved_before = len(prices(seeded, "spotify", PriceStatus.APPROVED))
    run(seeded, "spotify", fixture("spotify.html").replace("₺199 / ay", "₺229 / ay"))
    assert len(prices(seeded, "spotify", PriceStatus.APPROVED)) == approved_before == 0


def test_no_notify_address_means_no_email(seeded, memory_email, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_notify_email", "")
    run(seeded, "icloud-plus", "<html></html>")
    assert memory_email == []


# ---------- "Son kontrol" ----------


def test_last_check_ignores_failed_runs(seeded):
    svc = service(seeded, "icloud-plus")
    run(seeded, "icloud-plus", "<html>bozuk</html>")
    assert last_check_time(seeded) is None and last_check_time(seeded, svc.id) is None
    run(seeded, "icloud-plus", fixture("icloud_plus.html"))
    assert last_check_time(seeded, svc.id) == T


# ---------- Yerel dosyayla deneme ve komut ----------


def test_local_file_check(seeded, evidence_dir):
    html = fixture("spotify.html").replace("₺199 / ay", "₺239 / ay")
    outcome = check_service(seeded, service(seeded, "spotify"), CheckTrigger.MANUAL, FakeSite([]).client([]),
                            clock=lambda: T, html=html)
    [point] = outcome.created
    assert "yerel dosya (deneme)" in point.note
    saved = read_text(evidence_dir, point.evidence_path)
    assert "(yerel dosya)" in saved.splitlines()[0] and "₺239 / ay" in saved


def test_run_checks_command(seeded, connection, engine, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(run_checks, "SessionLocal", sessionmaker(bind=connection, join_transaction_mode="create_savepoint"))
    monkeypatch.setattr(run_checks, "engine", engine)
    edited = tmp_path / "spotify-deneme.html"
    edited.write_text(fixture("spotify.html").replace("₺159 / ay", "₺189 / ay"), encoding="utf-8")

    assert run_checks.main(["spotify", "--dosya", str(edited)], client=FakeSite([]).client([])) == 0
    out = capsys.readouterr().out
    assert "🔔 Spotify: Farklı fiyat görüldü" in out
    assert "Duo (aylık): yeni fiyat 189,00 ₺ onaya düştü." in out
    assert any(p.amount == Decimal("189.00") for p in prices(seeded, "spotify", PriceStatus.PENDING))

    service(seeded, "netflix").check_mode = CheckMode.MANUAL
    seeded.commit()
    assert run_checks.main(["netflix"], client=FakeSite([]).client([])) == 0
    assert "atlandı — Netflix elle kontrol modunda." in capsys.readouterr().out


# ---------- Kaynak sağlığı ----------


def test_source_health_order(seeded):
    run_pages(seeded, "microsoft-365", *M365)  # sorun yok
    run(seeded, "icloud-plus", "<html></html>")  # başarısız
    run(seeded, "spotify", fixture("spotify.html").replace("₺159 / ay", "₺179 / ay"))  # bekleyen
    make_service(seeded, "Okuyucusuz", slug="okuyucusuz")
    rows = source_health(seeded)
    order = [r.service.slug for r in rows]
    assert order.index("icloud-plus") < order.index("spotify") < order.index("microsoft-365")
    by_slug = {r.service.slug: r for r in rows}
    assert by_slug["icloud-plus"].status == "failed"
    assert by_slug["spotify"].status == "pending" and by_slug["spotify"].pending_count == 5
    assert by_slug["microsoft-365"].status == "ok"
    assert by_slug["okuyucusuz"].mode == "Okuyucu yok" and by_slug["grok"].mode == "Otomatik"
    assert by_slug["hepsiburada-premium"].mode == "Otomatik" and by_slug["hepsiburada-premium"].status == "pending"  # seed'den bekleyenler


def test_source_health_page_and_check_now(client, seeded, admin, clock, monkeypatch):
    csrf = login(client, admin[1], clock)
    html = client.get("/yonetim/kaynaklar").text
    assert "Kaynak sağlığı" in html and "Şimdi kontrol et" in html
    sid = service(seeded, "icloud-plus").id

    assert client.post(f"/yonetim/kaynaklar/{sid}/kontrol", data={}).status_code == 403  # CSRF
    assert count(seeded, CheckRun) == 0

    monkeypatch.setattr("app.routers.admin.page_client_factory",
                        lambda: FakeSite([(200, fixture("icloud_plus.html"))]).client([]))
    res = client.post(f"/yonetim/kaynaklar/{sid}/kontrol", data={"csrf_token": csrf}, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/yonetim/kaynaklar?mesaj=kontrol-tamam"
    [check] = seeded.scalars(select(CheckRun)).all()
    assert check.trigger == CheckTrigger.MANUAL and check.result == CheckResult.UNCHANGED

    no_fetcher = make_service(seeded, "Okuyucusuz", slug="okuyucusuz").id
    res = client.post(f"/yonetim/kaynaklar/{no_fetcher}/kontrol", data={"csrf_token": csrf})
    assert res.status_code == 400 and "okuyucu yok" in res.text


def test_source_health_requires_login(client):
    assert client.get("/yonetim/kaynaklar", follow_redirects=False).status_code == 303


# ---------- E-posta ----------


def test_email_addresses_are_masked_in_console(capsys):
    assert mask_email("ornek.admin@gmail.com") == "o***@gmail.com"
    ConsoleBackend().send(EmailMessage("ornek.admin@gmail.com", "Konu", "Gövde"))
    out = capsys.readouterr().out
    assert "ornek.admin@gmail.com" not in out and "o***@gmail.com" in out and "gönderilmedi" in out
