"""Planlı kontrolün özet e-postası: gerçekten okunan paket sayısı, kesinleşen zamlar, yeniden bakma."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.email.sender import EmailError
from app.fetchers import FETCHERS
from app.models import CheckRun, JobMark, NewsAlert, Plan, PricePoint, Service
from app.models.enums import Channel, CheckMode, CheckResult, CheckTrigger, Currency, Period, PriceStatus, SourceType
from app.scheduler.jobs import check_one, run_scheduled_checks
from app.scheduler.report import LONG_GAP, LOOK_AGAIN, MAIL_RETRY, SHORT_GAP, CheckReporter
from app.services import check_summary
from app.services.check_summary import MARK, build_summary, summary_email, unread_services
from app.services.checks import UNCONFIRMED, check_service, plan_for_spec
from app.timeutil import ISTANBUL
from tests.test_checks import evidence_dir, memory_email, seeded, service  # noqa: F401 (fixture'lar)
from tests.test_fetchers import FakeSite, fixture, fixture_responses

SLOT = datetime(2026, 12, 24, 11, 0, tzinfo=ISTANBUL)
SITE = "http://localhost:8000"


@pytest.fixture
def session_factory(connection):
    return sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)


@pytest.fixture
def three(seeded: Session) -> Session:
    """Sadece üç servis aktif, bütün paketlerinin fiyatı sayfadakiyle aynı ve onaylı."""
    slugs = ("icloud-plus", "netflix", "hepsiburada-premium")
    seeded.execute(update(Service).where(Service.slug.not_in(slugs)).values(is_active=False))
    seeded.execute(update(PricePoint).values(status=PriceStatus.REJECTED))
    seeded.expire_all()
    for slug in slugs:
        svc = service(seeded, slug)
        outcome = check_service(seeded, svc, CheckTrigger.MANUAL, FakeSite(fixture_responses(slug)).client([]),
                                clock=lambda: SLOT - timedelta(days=9))
        for point in outcome.created:
            point.status, point.effective_from, point.approved_by = PriceStatus.APPROVED, date(2026, 1, 1), "test"
        covered = {plan_for_spec(seeded, svc, s).id for s in FETCHERS[slug]().plans}
        for plan in svc.plans:
            plan.is_active = plan.id in covered
    seeded.commit()
    return seeded


def check(db: Session, slug: str, *responses, at: datetime = SLOT + timedelta(minutes=1)) -> CheckRun:
    site = FakeSite(list(responses) or fixture_responses(slug))
    run = check_service(db, service(db, slug), CheckTrigger.SCHEDULE, site.client([]), clock=lambda: at, notify=False).run
    db.commit()
    return run


def mail(db: Session) -> tuple[str, str]:
    db.expire_all()
    return summary_email(build_summary(db, SLOT), SITE)


def icloud(price: str) -> tuple[int, str]:
    return 200, fixture("icloud_plus.html").replace(">49,99 TL<", f">{price} TL<")


def test_everything_read_and_no_rise(three, memory_email):
    for slug in ("icloud-plus", "netflix", "hepsiburada-premium"):
        check(three, slug)
    total = sum(p.is_active for s in three.scalars(select(Service).where(Service.is_active.is_(True))) for p in s.plans)
    subject, body = mail(three)
    assert subject == f"✅ Zam yok — {total} paketin hepsi kontrol edildi (24 Aralık 11:00)"
    assert f"3 platformun {total} paketinin hepsini" in body and "HİÇBİRİNDE ZAM YOK" in body
    assert "- Dizi & Film: 1 platform, 3 paket" in body and "24.12.2026 11:01–11:01" in body and "gecikmeli" not in body
    assert "Hepsiburada Premium sitesi programlara kapalı. 2 paketine canlı sayfadan değil" in body and "30 Kas 2026" in body
    assert memory_email == []  # servis başına ayrı e-posta yok


@pytest.mark.parametrize("slug", sorted(FETCHERS))
def test_every_package_is_counted_as_read(seeded, slug):
    svc = service(seeded, slug)
    run = check(seeded, slug)
    assert set(run.details["read"]) == {plan_for_spec(seeded, svc, s).id for s in FETCHERS[slug]().plans}


def test_package_behind_a_login_is_named_not_counted(three):
    """Giriş isteyen sayfadaki paket okunmuş gibi sayılmaz, "hepsi" denmez, boşuna yeniden bakılmaz."""
    three.add(Plan(service=service(three, "netflix"), name="Öğrenci", period=Period.MONTHLY, channel=Channel.WEB,
                   currency=Currency.TRY, manual_check=True, source_url="https://example.com/ogrenci"))
    three.commit()
    for slug in ("icloud-plus", "netflix", "hepsiburada-premium"):
        check(three, slug)
    subject, body = mail(three)
    summary = build_summary(three, SLOT)
    assert summary.manual == 1 and summary.read == summary.total - 1 and unread_services(three, SLOT) == []
    assert subject == f"✅ Zam yok — {summary.read} paket kontrol edildi, 1 paket elle (24 Aralık 11:00)"
    assert "hepsi" not in body and "BU FİYATLARIN HİÇBİRİNDE ZAM YOK" in body and "okunamadı" not in body
    assert "- Netflix: Öğrenci (aylık)" in body and "https://example.com/ogrenci" in body

    check(three, "netflix", (200, "<html>bakım</html>"), at=SLOT + timedelta(minutes=30))
    check(three, "netflix", (200, "<html>bakım</html>"), at=SLOT + timedelta(days=1))
    three.expire_all()
    later = build_summary(three, SLOT + timedelta(days=1))  # diğer iki servise bakılmadı, Netflix okunamadı
    subject, body = summary_email(later, SITE)
    assert later.read == 0 and subject.startswith("⚠️") and f"{later.total - 1} tanesi okunamadı" in body


@pytest.fixture
def google(three):
    """Üç servisin yanında Google AI: beş fiyat okunur, iki öğrenci paketinin fiyatı giriş ister."""
    svc = service(three, "google-ai")
    svc.is_active = True
    for slug in ("icloud-plus", "netflix", "hepsiburada-premium", "google-ai"):
        check(three, slug, at=SLOT - timedelta(days=2))
    for point in three.scalars(select(PricePoint).join(Plan).where(Plan.service_id == svc.id)):
        point.status = PriceStatus.APPROVED
    three.commit()
    for slug in ("icloud-plus", "netflix", "hepsiburada-premium"):
        check(three, slug)
    return three


def test_student_offer_is_looked_at_but_its_price_is_not_claimed(google):
    check(google, "google-ai")
    subject, body = mail(google)
    summary = build_summary(google, SLOT)
    assert len(summary.offers) == 2 and summary.manual == 0 and summary.read == summary.total - 2
    assert subject == f"✅ Zam yok — {summary.read} paket kontrol edildi, 2 öğrenci paketi duruyor (24 Aralık 11:00)"
    assert "hepsi" not in body and "elle" not in body.lower() and "okunamadı" not in body
    assert "Google AI Pro Öğrenci (aylık), Google AI Pro + YouTube Premium Öğrenci (aylık)" in body
    assert "fiyatın aynı kaldığını buradan bilemem" in body
    assert unread_services(google, SLOT) == []


def test_changed_student_offer_is_reported(google):
    plans, offer, cards = fixture_responses("google-ai")
    check(google, "google-ai", plans, (200, offer[1].replace("en fazla 4 yıl", "en fazla 2 yıl")), cards)
    subject, body = mail(google)
    assert subject.startswith("⚠️ Zam yok — ") and "2 öğrenci paketi DEĞİŞMİŞ OLABİLİR" in subject
    assert '"en fazla 4 yıl" yazısı artık yok' in body and "https://one.google.com/ai-student" in body


def test_unreadable_student_page_does_not_stop_the_prices(google):
    plans, _, cards = fixture_responses("google-ai")
    run = check(google, "google-ai", plans, (200, "<html>bakım</html>"), cards)
    summary = build_summary(google, SLOT)
    assert len(run.details["read"]) == 5 and run.details["offers"] == {} and summary.total - summary.read == 2
    assert [slug for _, slug in unread_services(google, SLOT)] == ["google-ai"]  # özetten önce yeniden bakılır
    assert "2 tanesi okunamadı" in mail(google)[1]


def test_unread_package_is_never_counted(three):
    check(three, "icloud-plus")
    check(three, "netflix", (200, "<html>bakım</html>"))
    subject, body = mail(three)  # Hepsiburada'ya hiç bakılmadı
    summary = build_summary(three, SLOT)
    assert summary.total - summary.read == 5 and subject.startswith("⚠️ Zam yok — ") and f"{summary.read}/{summary.total}" in subject
    assert "hepsi" not in subject and "hepsini" not in body and "OKUNANLARIN HİÇBİRİNDE" in body
    assert "- Netflix: Temel (aylık), Standart (aylık), Premium (aylık)" in body and "- Hepsiburada Premium: " in body
    assert {slug for _, slug in unread_services(three, SLOT)} == {"netflix", "hepsiburada-premium"}
    check(three, "netflix", at=SLOT + timedelta(minutes=20))  # ikinci bakışta okundu
    assert {slug for _, slug in unread_services(three, SLOT)} == {"hepsiburada-premium"}


def test_rise_is_written_only_after_the_second_look(three, memory_email):
    check(three, "netflix")
    check(three, "hepsiburada-premium")
    first = check(three, "icloud-plus", icloud("59,99"))
    subject, body = mail(three)
    assert UNCONFIRMED in first.message and subject.startswith("✅ Kesinleşen zam yok — ") and "ZAM GELDİ" not in body
    assert "KESİNLEŞMİŞ ZAM YOK" in body and "hiçbirinde" not in body.lower()
    assert "59,99" not in body and "iCloud" not in body + subject  # kesinleşmeden hiçbir servisin adı zamla anılmaz

    evening = SLOT.replace(hour=20)
    for slug in ("netflix", "hepsiburada-premium"):
        check(three, slug, at=evening)
    check(three, "icloud-plus", icloud("59,99"), at=evening)
    three.expire_all()
    subject, body = summary_email(build_summary(three, evening), SITE)
    assert subject.startswith("🔔 ZAM VAR: iCloud+ — ") and "(24 Aralık 20:00)" in subject
    assert "1 PAKETE ZAM GELDİ" in body and "iCloud+ — 50 GB (aylık)\n   49,99 ₺ → 59,99 ₺ (+%20,0)\n   Kaynak: https://support.apple.com" in body
    assert f"{SITE}/yonetim" in body and memory_email == []

    # Onaylanmadıysa sonraki özette yeni zam gibi değil, onay bekleyen olarak yazar
    morning = SLOT + timedelta(days=1)
    check(three, "icloud-plus", icloud("59,99"), at=morning)
    three.expire_all()
    summary = build_summary(three, morning)
    assert summary.changes == [] and summary.waiting == ["iCloud+ — 50 GB (aylık): 59,99 ₺"]


def test_full_disk_is_reported_before_it_stops_the_checks(monkeypatch, tmp_path):
    free = {"value": check_summary.LOW_DISK}
    monkeypatch.setattr(check_summary.shutil, "disk_usage", lambda folder: SimpleNamespace(free=free["value"]))
    assert check_summary.disk_warning(tmp_path) == ""
    free["value"] = 300 * 1024 ** 2
    assert "300 MB" in check_summary.disk_warning(tmp_path)


def test_drop_is_not_called_a_rise(three):
    for at in (SLOT - timedelta(days=1), SLOT):
        check(three, "icloud-plus", icloud("39,99"), at=at)
    subject, body = mail(three)
    assert subject.startswith("🔻 Zam yok, fiyatı düşen var: iCloud+") and "ZAM GELDİ" not in body and "49,99 ₺ → 39,99 ₺ (-%20,0)" in body


def test_late_check_says_so(three):
    check(three, "icloud-plus", at=SLOT + timedelta(hours=3))
    assert "14:00–14:00 (planlanan 11:00, gecikmeli yapıldı)" in mail(three)[1]


def test_blocked_service_is_listed_until_it_is_solved(three):
    check(three, "netflix", (403, "engel"))
    assert service(three, "netflix").check_mode == CheckMode.MANUAL
    assert "netflix" not in {slug for _, slug in unread_services(three, SLOT)}  # engelleyen siteye yeniden bakılmaz
    assert "- Netflix: Temel (aylık), Standart (aylık), Premium (aylık) (uzun süredir okunamıyor" in mail(three)[1]


def test_news_of_a_rise_is_never_in_the_mail(three):
    """Haber siteleri yazsa da resmi kaynakta kesinleşmeyen zamdan söz edilmez."""
    for host in ("a.example", "b.example"):
        three.add(NewsAlert(service=service(three, "hepsiburada-premium"), title="zam", url=f"https://{host}/1",
                            url_hash=host, found_at=SLOT - timedelta(hours=2), notified=False))
    three.commit()
    for slug in ("icloud-plus", "netflix", "hepsiburada-premium"):
        check(three, slug)
    subject, body = mail(three)
    assert subject.startswith("✅ Zam yok") and "example" not in body and "haber" not in body.lower()


# ---------- Ne zaman gönderilir? ----------


class Reporter:
    """Saati elle ilerletilen CheckReporter; yeniden bakmada servisler sırayla `looks` sonuçlarını alır."""

    def __init__(self, session_factory, engine, looks=()):
        self.looks, self.rechecked, self.online = list(looks), [], True
        self.now = SLOT + timedelta(minutes=9)
        self.reporter = CheckReporter(session_factory, engine, lambda: self.online, checks=self._checks)

    def _checks(self, session_factory, engine, targets):
        self.rechecked.append([slug for _, slug in targets])
        with session_factory() as db:
            for slug in self.looks.pop(0) if self.looks else ():
                check(db, slug, at=self.now)

    def pass_minutes(self, minutes: int):
        for _ in range(minutes):
            self.waiting = self.reporter.step(SLOT, self.now)
            self.now += timedelta(minutes=1)


@pytest.fixture
def earlier(three):
    """Önceki planlı saatin özeti gönderilmiş."""
    three.add(JobMark(name=MARK, done_at=SLOT - timedelta(hours=15)))
    three.commit()
    return three


def test_one_mail_per_check(earlier, session_factory, engine, memory_email):
    for slug in ("icloud-plus", "netflix", "hepsiburada-premium"):
        check(earlier, slug)
    runner = Reporter(session_factory, engine)
    runner.pass_minutes(1)
    assert len(memory_email) == 1 and memory_email[0].subject.startswith("✅ Zam yok")
    runner.pass_minutes(90)
    Reporter(session_factory, engine).pass_minutes(5)  # program yeniden başlasa da ikinci kez gitmez
    assert len(memory_email) == 1 and runner.rechecked == []


def minutes(gap: timedelta) -> int:
    return int(gap.total_seconds() // 60)


def test_unread_service_is_looked_at_again_before_the_mail(earlier, session_factory, engine, memory_email):
    check(earlier, "icloud-plus")
    check(earlier, "netflix")
    check(earlier, "hepsiburada-premium", (200, "<html>bakım</html>"), (200, "<html>bakım</html>"))
    runner = Reporter(session_factory, engine, looks=[[], ["hepsiburada-premium"]])
    runner.pass_minutes(minutes(SHORT_GAP))
    assert runner.rechecked == [] and memory_email == []  # hemen değil, biraz sonra
    runner.pass_minutes(1)
    assert len(runner.rechecked) == 1 and memory_email == []
    runner.pass_minutes(minutes(LONG_GAP) + 1)
    assert runner.rechecked == [["hepsiburada-premium"]] * 2  # okundu: kalan bakışlar beklenmez
    [sent] = memory_email
    assert "paketin hepsi kontrol edildi" in sent.subject


def test_mail_goes_with_the_missing_ones_named_if_they_stay_unread(earlier, session_factory, engine, memory_email):
    check(earlier, "icloud-plus")
    runner = Reporter(session_factory, engine)
    runner.pass_minutes(60)
    assert len(runner.rechecked) == len(LOOK_AGAIN)
    [sent] = memory_email
    assert sent.subject.startswith("⚠️") and "- Netflix: " in sent.body


def test_an_unread_package_does_not_hold_the_mail_for_long(earlier, session_factory, engine, memory_email):
    runner = Reporter(session_factory, engine)  # hiçbiri okunamadı
    runner.pass_minutes(1)
    assert runner.waiting is True and memory_email == []  # yeniden bakılacak: bilgisayar uyumasın
    runner.pass_minutes(minutes(sum(LOOK_AGAIN, timedelta())))
    assert len(memory_email) == 1 and runner.waiting is False
    assert sum(LOOK_AGAIN, timedelta()) < timedelta(hours=1)


def test_app_store_is_looked_at_only_after_apple_renews_the_page(three, session_factory, engine):
    """Apple eksik listeyi 15 dakika hafızasında tutar: 2 dakika sonra bakmak aynı listeyi getirir."""
    reporter = CheckReporter(session_factory, engine, lambda: True)
    unread = [(1, "inshot"), (2, "netflix"), (3, "snapchat-plus")]
    assert reporter._worth_a_look(unread) == [(2, "netflix")]
    reporter._looks = 1
    assert reporter._worth_a_look(unread) == unread
    assert all(gap > timedelta(minutes=15) for gap in LOOK_AGAIN[1:])


def test_short_look_is_skipped_when_only_the_app_store_is_left(earlier, session_factory, engine, memory_email, monkeypatch):
    runner = Reporter(session_factory, engine)
    monkeypatch.setattr(runner.reporter, "_unread", lambda slot: [(1, "inshot")])
    runner.pass_minutes(minutes(LONG_GAP))
    assert runner.waiting is True and runner.rechecked == []
    runner.pass_minutes(1)
    assert runner.rechecked == [["inshot"]]


def test_waiting_for_the_network_does_not_keep_the_computer_awake(earlier, session_factory, engine, memory_email):
    runner = Reporter(session_factory, engine)
    runner.pass_minutes(1)
    runner.online = False
    runner.pass_minutes(30)
    assert runner.waiting is False and runner.rechecked == [] and memory_email == []
    runner.online = True
    runner.pass_minutes(minutes(sum(LOOK_AGAIN, timedelta())))
    assert len(memory_email) == 1


def test_unsent_summary_is_retried(earlier, session_factory, engine, memory_email, monkeypatch):
    for slug in ("icloud-plus", "netflix", "hepsiburada-premium"):
        check(earlier, slug)
    runner = Reporter(session_factory, engine)
    with monkeypatch.context() as patch:
        patch.setattr("app.email.sender.send_email", lambda *a: (_ for _ in ()).throw(EmailError("bağlantı yok")))
        runner.pass_minutes(5)
    runner.pass_minutes(int(MAIL_RETRY.total_seconds() // 60) + 1)
    assert len(memory_email) == 1


def test_first_installation_does_not_report_an_old_check(three, session_factory, engine, memory_email):
    runner = Reporter(session_factory, engine)
    runner.pass_minutes(60)
    assert memory_email == [] and runner.rechecked == []
    assert three.get(JobMark, MARK).done_at == SLOT


def test_scheduled_run_sends_no_mail_per_service(three, session_factory, engine, memory_email):
    svc = service(three, "netflix")
    site = FakeSite([(403, "engel")])
    result = check_one(session_factory, engine, svc.id, svc.slug, CheckTrigger.SCHEDULE, site.client([]))
    assert result.run.result == CheckResult.FAILED and memory_email == []
    site = FakeSite(fixture_responses("hepsiburada-premium") + fixture_responses("icloud-plus"))
    run_scheduled_checks(session_factory, engine, client_factory=lambda: site.client([]))
    assert memory_email == []
