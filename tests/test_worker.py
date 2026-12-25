"""Adım 9: zamanlanmış işler, servis kilidi, TCMB kuru ve "sadece yeni durumda e-posta"."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.config import Settings, parse_clock_times
from app.fetchers import FETCHERS, get_fetcher
from app.fetchers.base import ParseError
from app.models import CheckRun, FxRate, Service
from app.models.enums import CheckMode, CheckResult, CheckTrigger
from app.scheduler.awake import KeepAwake
from app.scheduler.due import DueRunner, latest_slot, next_slot
from app.scheduler.jobs import check_one, checkable_service_ids, run_fx_update, run_scheduled_checks
from app.services.fx import TCMB_TODAY_URL, FxOutcome, parse_tcmb, update_fx_rate
from app.services.locks import ServiceBusy, lock_name, service_lock
from app.timeutil import ISTANBUL
from app.worker import JOB_DEFAULTS, configure
from tests.test_checks import T, evidence_dir, memory_email, run, seeded, service  # noqa: F401 (fixture'lar)
from tests.test_fetchers import FakeSite, fixture, fixture_pages, fixture_urls, fixture_responses

TCMB_XML = fixture("tcmb_today.xml")


@pytest.fixture
def session_factory(connection):
    return sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)


# ---------- Ayarlar ----------


def test_parse_clock_times():
    assert parse_clock_times("19:00, 09:00") == [(9, 0), (19, 0)]
    assert parse_clock_times("00:05") == [(0, 5)]
    for bad in ("9:00", "24:00", "09:60", "09.00", "", "09:00,09:00"):
        with pytest.raises(ValueError):
            parse_clock_times(bad)


def test_schedule_settings_defaults_and_validation():
    settings = Settings(_env_file=None)
    assert settings.check_time_list == [(11, 0), (20, 0)]
    assert settings.fx_time_value == (10, 0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, check_times="9")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, fx_time="10:00,11:00")  # kur günde bir kez


# ---------- Zamanlayıcı ----------


def jobs_by_id(settings: Settings) -> dict:
    scheduler = configure(BackgroundScheduler(timezone=ISTANBUL, job_defaults=JOB_DEFAULTS), settings)
    scheduler.start(paused=True)  # varsayılanlar işlere başlatınca uygulanır; paused: hiçbir iş çalışmaz
    try:
        return {job.id: job for job in scheduler.get_jobs()}
    finally:
        scheduler.shutdown(wait=False)


def next_fire(job, now: datetime) -> datetime:
    return job.trigger.get_next_fire_time(None, now)


def test_jobs_run_at_istanbul_times():
    jobs = jobs_by_id(Settings(_env_file=None))
    assert set(jobs) == {"checks-1100", "checks-2000", "fx", "catch-up"}
    now = datetime(2026, 12, 8, 5, 0, tzinfo=UTC)  # İstanbul 08:00
    assert next_fire(jobs["checks-1100"], now) == datetime(2026, 12, 8, 11, 0, tzinfo=ISTANBUL)
    assert next_fire(jobs["checks-1100"], now).astimezone(UTC).hour == 8  # UTC+3
    assert next_fire(jobs["checks-2000"], now) == datetime(2026, 12, 8, 20, 0, tzinfo=ISTANBUL)
    assert next_fire(jobs["fx"], now) == datetime(2026, 12, 8, 10, 0, tzinfo=ISTANBUL)


def test_jobs_follow_env_times():
    jobs = jobs_by_id(Settings(_env_file=None, check_times="14:32", fx_time="14:35"))
    assert set(jobs) == {"checks-1432", "fx", "catch-up"}
    now = datetime(2026, 12, 8, 11, 0, tzinfo=UTC)  # İstanbul 14:00
    assert next_fire(jobs["checks-1432"], now) == datetime(2026, 12, 8, 14, 32, tzinfo=ISTANBUL)


def test_jobs_never_overlap():
    for job in jobs_by_id(Settings(_env_file=None)).values():
        assert job.max_instances == 1 and job.coalesce is True


# ---------- Kaçan işlerin telafisi ----------


def ist(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=ISTANBUL)


class Mac:
    """Saati elle ilerletilen DueRunner: hangi planlı saat için ne yapıldığını kaydeder."""

    def __init__(self, session_factory, engine, start: datetime, mail=lambda *a: True):
        self.now, self.online, self.checks, self.fx, self.news = start, True, [], 0, 0
        self.error: Exception | None = None
        self.reports: list[datetime] = []
        self.runner = DueRunner(
            session_factory, engine, Settings(_env_file=None, check_times="09:00,19:00"),
            clock=lambda: self.now, network=lambda: self.online, checks=self._checks, fx=self._fx, news=self._news, mail=mail,
            report=lambda slot, now: self.reports.append(slot),
        )

    def _checks(self, session_factory, engine, not_checked_since):
        self.checks.append(not_checked_since)
        if self.error:
            raise self.error

    def _fx(self, session_factory):
        self.fx += 1

    def _news(self, session_factory, engine) -> int:
        self.news += 1
        return 6

    def awake(self, minutes: int) -> None:
        for _ in range(minutes):
            self.now += timedelta(minutes=1)
            self.runner.run_due()

    def sleep_until(self, moment: datetime) -> None:
        self.now = moment
        self.runner.run_due()  # uyanır uyanmaz ilk yoklama


def test_slots():
    times = [(9, 0), (19, 0)]
    assert latest_slot(times, ist(9, 12)) == ist(9, 9) and next_slot(times, ist(9, 12)) == ist(9, 19)
    assert latest_slot(times, ist(9, 9)) == ist(9, 9)  # tam saatinde
    assert latest_slot(times, ist(9, 3)) == ist(8, 19) and next_slot(times, ist(9, 20)) == ist(10, 9)


def test_missed_checks_are_made_up_once_after_wake(seeded, session_factory, engine):
    mac = Mac(session_factory, engine, ist(8, 19, 30))
    mac.awake(5)
    assert mac.checks == [ist(8, 19)]
    mac.sleep_until(ist(12, 14, 59))  # günlerce uyudu: 7 kontrol kaçtı
    assert len(mac.checks) == 1  # uyanır uyanmaz değil, bağlantı otursun
    mac.awake(30)
    assert mac.checks == [ist(8, 19), ist(12, 9)]  # tek telafi
    assert mac.fx == 2


def test_check_starts_on_time_when_awake(seeded, session_factory, engine):
    mac = Mac(session_factory, engine, ist(9, 8, 40))
    mac.awake(19)
    assert mac.checks == []  # 08:59: dünkü 19:00 telafi edilmez, 09:00'a az kaldı
    mac.awake(1)
    assert mac.checks == [ist(9, 9)]


def test_short_wakes_during_sleep_do_nothing(seeded, session_factory, engine):
    mac = Mac(session_factory, engine, ist(9, 3))
    for hour in range(10, 18):  # uykuda saatte bir, birkaç saniyelik uyanma
        mac.sleep_until(ist(9, hour))
    assert mac.checks == [] and mac.fx == 0


def test_offline_waits_and_then_runs(seeded, session_factory, engine):
    mac = Mac(session_factory, engine, ist(9, 12))
    mac.online = False
    mac.awake(10)
    assert mac.checks == [] and mac.fx == 0
    mac.online = True
    mac.awake(5)
    assert mac.checks == [ist(9, 9)] and mac.fx == 1


def test_database_down_waits_without_requests(seeded, session_factory, engine):
    def down():
        raise OperationalError("SELECT 1", {}, Exception("bağlantı reddedildi"))

    mac = Mac(down, engine, ist(9, 12))
    mac.awake(5)  # hata dışarı taşmaz, siteye istek yok
    assert mac.checks == [] and mac.fx == 0
    mac.runner._session_factory = session_factory
    mac.awake(5)
    assert mac.checks == [ist(9, 9)] and mac.fx == 1


def test_failed_run_is_not_repeated_every_minute(seeded, session_factory, engine):
    mac = Mac(session_factory, engine, ist(9, 12))
    mac.error = RuntimeError("beklenmeyen")
    with pytest.raises(RuntimeError):
        mac.awake(1)
    mac.awake(20)
    assert mac.checks == [ist(9, 9)]


class Awake:
    def __init__(self):
        self.held = False

    def hold(self):
        self.held = True

    def release(self):
        self.held = False


def test_computer_stays_awake_until_the_summary_is_sent(seeded, session_factory, engine):
    mac = Mac(session_factory, engine, ist(9, 12))
    awake, during, waiting = Awake(), [], [True, True, False]
    mac.runner._awake = awake
    mac.runner._checks = lambda *a, **k: during.append(awake.held)
    mac.runner._report = lambda slot, now: waiting.pop(0) if waiting else False
    mac.awake(1)
    assert during == [True] and awake.held  # kontrol bitti, okunamayana yeniden bakılacak
    mac.awake(1)
    assert awake.held
    mac.awake(1)
    assert not awake.held  # özet gitti


def test_failed_check_does_not_keep_the_computer_awake(seeded, session_factory, engine):
    mac = Mac(session_factory, engine, ist(9, 12))
    mac.runner._awake, mac.error = Awake(), RuntimeError("beklenmeyen")
    with pytest.raises(RuntimeError):
        mac.awake(1)
    assert mac.checks == [ist(9, 9)] and not mac.runner._awake.held


def test_keep_awake_runs_and_stops_the_command():
    awake = KeepAwake("sleep 30")
    awake.hold()
    process = awake._process
    awake.hold()  # ikinci kez başlatılmaz
    assert awake._process is process and process.poll() is None
    awake.release()
    awake.release()
    assert process.poll() is not None


@pytest.mark.parametrize("command", ["", "/olmayan/komut -i"])
def test_keep_awake_is_optional(command):
    awake = KeepAwake(command)
    awake.hold()
    awake.release()


def test_summary_belongs_to_the_checked_slot(seeded, session_factory, engine):
    mac = Mac(session_factory, engine, ist(9, 8))
    mac.awake(50)
    assert set(mac.reports) == {ist(8, 19)}  # sabah kontrolü henüz yapılmadı
    mac.sleep_until(ist(9, 13, 30))  # Mac 09:00'da kapalıydı: kontrol ve özet açılınca
    mac.awake(3)
    assert mac.checks[-1] == ist(9, 9) and mac.reports[-1] == ist(9, 9)


def test_services_checked_after_slot_are_not_requested_again(seeded, session_factory, engine):
    targets = checkable_service_ids(seeded)
    slot = ist(9, 9)
    for index, (service_id, _) in enumerate(targets):
        started = slot + timedelta(hours=1) if index else slot - timedelta(minutes=1)
        seeded.add(CheckRun(service_id=service_id, started_at=started, trigger=CheckTrigger.MANUAL))
    seeded.flush()
    assert checkable_service_ids(seeded, not_checked_since=slot) == targets[:1]

    seeded.add(CheckRun(service_id=targets[0][0], started_at=slot, trigger=CheckTrigger.SCHEDULE))
    seeded.flush()
    mac = Mac(session_factory, engine, ist(9, 12))  # süreç yeniden başlasa da kontrol tekrarlanmaz
    mac.awake(5)
    assert mac.checks == []


def test_news_is_scanned_hourly_and_not_while_sleeping(seeded, session_factory, engine):
    mac = Mac(session_factory, engine, ist(9, 12))
    mac.awake(130)
    assert mac.news == 3
    mac.sleep_until(ist(12, 14))
    assert mac.news == 3  # uyanır uyanmaz değil
    mac.awake(5)
    assert mac.news == 4


# ---------- Kilit ----------


def test_service_lock_blocks_second_check(engine):
    with service_lock(engine, 999_001):
        with pytest.raises(ServiceBusy):
            with service_lock(engine, 999_001):
                pass
        with service_lock(engine, 999_002):  # başka servis serbest
            pass
    with service_lock(engine, 999_001):  # bırakıldıktan sonra tekrar alınabilir
        pass


def test_service_lock_released_on_error(engine):
    with pytest.raises(RuntimeError):
        with service_lock(engine, 999_003):
            raise RuntimeError("kontrol patladı")
    with service_lock(engine, 999_003):
        pass


def test_lock_name_includes_database(engine):
    assert lock_name(engine, 5) == f"{engine.url.database}:check:5"


def test_busy_service_is_skipped_without_check_run(seeded, session_factory, engine):
    spotify = service(seeded, "spotify")
    site = FakeSite([])
    with service_lock(engine, spotify.id):
        result = check_one(session_factory, engine, spotify.id, "spotify", CheckTrigger.SCHEDULE, site.client([]))
    assert result.run is None and "zaten çalışıyor" in result.skipped
    assert site.requests == []  # siteye istek atılmadı
    assert seeded.scalars(select(CheckRun).where(CheckRun.service_id == spotify.id)).all() == []


# ---------- Zamanlanmış kontrol ----------


def test_checkable_services_only_auto_with_fetcher(seeded):
    assert {slug for _, slug in checkable_service_ids(seeded)} == set(FETCHERS)
    service(seeded, "spotify").check_mode = CheckMode.MANUAL
    service(seeded, "icloud-plus").is_active = False
    seeded.flush()
    assert "spotify" not in [slug for _, slug in checkable_service_ids(seeded)]
    assert "icloud-plus" not in [slug for _, slug in checkable_service_ids(seeded)]


def test_scheduled_checks_write_check_runs(seeded, session_factory, engine, memory_email):
    # Servisler checkable_service_ids sırasıyla kontrol edilir; microsoft-365 sunucu hatası verir
    order = [slug for _, slug in checkable_service_ids(seeded)]
    responses, requested = [], set()
    for slug in order:
        if slug == "microsoft-365":
            responses += [(500, "hata")] * 3
            continue
        if get_fetcher(slug).archived_pages:
            responses += fixture_responses(slug)
            continue
        for url, html in zip(fixture_urls(slug), fixture_pages(slug), strict=True):
            if url not in requested:  # iki servisin ortak sayfası turda bir kez istenir
                requested.add(url)
                responses.append((200, html))
    site = FakeSite(responses)
    results = run_scheduled_checks(session_factory, engine, client_factory=lambda: site.client([]))

    by_slug = {r.slug: r.run for r in results}
    assert set(by_slug) == set(FETCHERS)
    assert by_slug["icloud-plus"].result == CheckResult.UNCHANGED
    assert by_slug["microsoft-365"].result == CheckResult.FAILED  # okunamadı, diğerleri yine çalıştı
    assert all(r.trigger == CheckTrigger.SCHEDULE for r in by_slug.values())
    assert len(seeded.scalars(select(CheckRun)).all()) == len(FETCHERS)
    # Her resmi sayfa en fazla 1 kez; sadece hata veren için + 2 tekrar (onun ek sayfası artık istenmez)
    failed = get_fetcher("microsoft-365")
    pages = {u for s in FETCHERS for u in fixture_urls(s)} - set(failed.extra_urls)
    copy_lists = sum(len(f.archived_pages) for f in FETCHERS.values())
    assert len(site.page_requests()) == len(pages) + copy_lists + 2


def test_unexpected_error_in_one_service_does_not_stop_others(seeded, session_factory, engine, monkeypatch):
    import app.scheduler.jobs as jobs

    real = jobs.check_service

    def flaky(db, svc, *args, **kwargs):
        if svc.slug == "icloud-plus":
            raise RuntimeError("beklenmeyen")
        return real(db, svc, *args, **kwargs)

    monkeypatch.setattr(jobs, "check_service", flaky)
    order = [slug for _, slug in checkable_service_ids(seeded) if slug != "icloud-plus"]
    site = FakeSite([r for slug in order for r in fixture_responses(slug)])
    results = run_scheduled_checks(session_factory, engine, client_factory=lambda: site.client([]))
    assert [r.slug for r in results] == order


# ---------- Sadece yeni durumda e-posta ----------


def test_block_after_ordinary_failure_is_emailed(seeded, memory_email):
    run(seeded, "icloud-plus", "<html></html>")
    assert memory_email == []  # tek başarısız okuma bildirilmez
    run(seeded, "icloud-plus", (403, "erişim yok"))  # site engelledi: artık okunamayacak
    assert len(memory_email) == 1


def test_already_pending_price_is_not_emailed_again(seeded, memory_email):
    html = fixture("icloud_plus.html").replace(">49,99 TL<", ">59,99 TL<")
    for hours in (0, 9, 24, 33):  # ikinci kontrolde kesinleşir, sonra aynı fiyat onay bekler
        run(seeded, "icloud-plus", html, at=T + timedelta(hours=hours))
    assert len(memory_email) == 1
    for hours in (48, 57):  # onaylanmadan bir zam daha: yeni durum
        run(seeded, "icloud-plus", html.replace(">59,99 TL<", ">64,99 TL<"), at=T + timedelta(hours=hours))
    assert len(memory_email) == 2


# ---------- TCMB kuru ----------


def test_parse_tcmb_fixture():
    rate = parse_tcmb(TCMB_XML)
    assert rate.day == date(2026, 12, 7)
    assert rate.usd_try == Decimal("51.0205")  # döviz satış (ForexSelling), alış değil


@pytest.mark.parametrize("xml", [
    "<html>bakım</html>",
    "bu xml değil <",
    TCMB_XML.replace('Tarih="07.12.2026"', 'Tarih="7 Aralık"'),
    TCMB_XML.replace("<ForexSelling>51.0205</ForexSelling>", "<ForexSelling></ForexSelling>"),
    TCMB_XML.replace("<ForexSelling>51.0205</ForexSelling>", "<ForexSelling>-1</ForexSelling>"),
    TCMB_XML.replace("<ForexSelling>51.0205</ForexSelling>", "<ForexSelling>abc</ForexSelling>"),
    TCMB_XML.replace('CurrencyCode="USD"', 'CurrencyCode="XXX"'),
])
def test_parse_tcmb_rejects_bad_input(xml):
    with pytest.raises(ParseError):
        parse_tcmb(xml)


def tcmb_client(*responses):
    site = FakeSite(list(responses))
    return site, site.client([])


def test_update_fx_rate_saves_once(db):
    site, client = tcmb_client((200, TCMB_XML), (200, TCMB_XML))
    assert update_fx_rate(db, client)[0] == FxOutcome.SAVED
    assert db.get(FxRate, date(2026, 12, 7)).usd_try == Decimal("51.0205")
    outcome, message = update_fx_rate(db, client)  # hafta sonu aynı bülten tekrar gelir
    assert outcome == FxOutcome.ALREADY_SAVED and "zaten kayıtlı" in message
    assert str(site.page_requests()[0].url) == TCMB_TODAY_URL


def test_update_fx_rate_failure_saves_nothing(db):
    _, client = tcmb_client((200, "<html>bakım</html>"))
    outcome, message = update_fx_rate(db, client)
    assert outcome == FxOutcome.FAILED and "alınamadı" in message
    assert db.scalars(select(FxRate)).all() == []


def test_fx_job_commits_and_notifies_on_long_failure(db, session_factory, memory_email, monkeypatch):
    _, client = tcmb_client((200, TCMB_XML))
    assert run_fx_update(session_factory, client_factory=lambda: client)[0] == FxOutcome.SAVED
    assert db.get(FxRate, date(2026, 12, 7)) is not None and memory_email == []

    # Bir günlük aksama bildirilmez, uzun sürerse bildirilir
    for day, mails in ((date(2026, 12, 9), 0), (date(2026, 12, 25), 1)):
        monkeypatch.setattr("app.scheduler.jobs.today_istanbul", lambda: day)
        _, client = tcmb_client((403, "erişim yok"))
        assert run_fx_update(session_factory, client_factory=lambda: client)[0] == FxOutcome.FAILED
        assert len(memory_email) == mails
    [mail] = memory_email
    assert "TCMB kuru alınamadı" in mail.subject
