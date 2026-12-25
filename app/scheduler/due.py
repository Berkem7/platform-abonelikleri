"""Zamanı gelmiş işleri bulup yapar; Mac uykudayken kaçan işler uyanınca bir kez telafi edilir.

Planlı saatlerin yanında her dakika çalışan yoklama da aynı run_due()'yu çağırır. Kurallar:
- Sadece en son geçen planlı saat dikkate alınır: kaç kontrol kaçmış olursa olsun tek kontrol yapılır.
- O saatten sonra zaten kontrol edilmiş servis (ör. admin elle başlattı) tekrar istenmez.
- Sıradaki planlı saate az kaldıysa telafi edilmez, o kontrol beklenir.
- Mac yeni uyandıysa, internet yoksa veya veritabanı kapalıysa hiçbir siteye istek atılmaz;
  sonraki dakikada yeniden bakılır.
- Zam haberleri (RSS) saatte bir taranır; kaçan taramalar telafi edilmez, uyanınca bir kez bakılır.
- Alarm bildirimleri her dakika bakılır; e-posta gönderilemezse 30 dakika sonra yeniden denenir.
- Veritabanı yedeği günde bir kez alınır; Mac kapalıysa açılınca. Alınamazsa 30 dakikada bir denenir.
- Planlı kontrol bitince okunamayanlara yeniden bakılır ve tek özet e-posta gider (report.py).
- Kontrol başlayınca özet gidene kadar bilgisayarın kendiliğinden uykuya geçmesi geciktirilir (awake.py).
- Siteye istek atılan bir iş, hata olsa da aynı planlı saat için yeniden denenmez.
"""

import logging
import socket
from collections.abc import Callable
from datetime import date, datetime, timedelta
from threading import Lock

from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.scheduler.awake import KeepAwake
from app.scheduler.jobs import (
    checkable_service_ids,
    notify_backup_failed,
    run_backup,
    run_fx_update,
    run_mail_jobs,
    run_news_scan,
    run_scheduled_checks,
)
from app.scheduler.report import CheckReporter
from app.services.backup import backup_due
from app.timeutil import now_istanbul

logger = logging.getLogger("app.scheduler")

POLL_SECONDS = 60
# Yoklamalar arasında bu kadar boşluk varsa Mac uyumuştur
SLEEP_GAP = timedelta(seconds=POLL_SECONDS * 2.5)
# Uyanınca biraz beklenir: Wi-Fi bağlansın, uykudaki birkaç saniyelik kısa uyanmalarda iş başlamasın
SETTLE_TIME = timedelta(seconds=60)
# Sıradaki planlı saate bundan az kaldıysa telafi yapılmaz (siteler kısa arayla iki kez istenmesin)
NEXT_SLOT_MARGIN = timedelta(minutes=30)
NEWS_INTERVAL = timedelta(hours=1)
MAIL_RETRY = timedelta(minutes=30)
BACKUP_RETRY = timedelta(minutes=30)
# Sadece bağlantı kurulabiliyor mu diye bakılır, sayfa istenmez
NETWORK_PROBES = ("www.tcmb.gov.tr", "www.apple.com", "www.netflix.com")


def network_available() -> bool:
    for host in NETWORK_PROBES:
        try:
            socket.create_connection((host, 443), timeout=5).close()
            return True
        except OSError:
            continue
    return False


def latest_slot(times: list[tuple[int, int]], now: datetime) -> datetime:
    """now anında veya öncesindeki en son planlı saat (gerekirse dünkü)."""
    return max(slot for slot in _slots(times, now) if slot <= now)


def next_slot(times: list[tuple[int, int]], now: datetime) -> datetime:
    return min(slot for slot in _slots(times, now) if slot > now)


def _slots(times: list[tuple[int, int]], now: datetime) -> list[datetime]:
    return [
        (now + timedelta(days=offset)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        for offset in (-1, 0, 1)
        for hour, minute in times
    ]


class DueRunner:
    def __init__(
        self,
        session_factory: sessionmaker,
        engine: Engine,
        settings: Settings,
        clock: Callable[[], datetime] = now_istanbul,
        network: Callable[[], bool] = network_available,
        checks: Callable = run_scheduled_checks,
        fx: Callable = run_fx_update,
        news: Callable = run_news_scan,
        mail: Callable = run_mail_jobs,
        backup: Callable = run_backup,
        report: Callable[[datetime, datetime], bool] | None = None,
        awake: KeepAwake | None = None,
    ):
        self._session_factory, self._engine = session_factory, engine
        self._check_times, self._fx_times = settings.check_time_list, [settings.fx_time_value]
        self._clock, self._network, self._checks, self._fx, self._news = clock, network, checks, fx, news
        self._mail, self._mail_after = mail, clock()
        self._settings, self._backup, self._backup_after = settings, backup, clock()
        self._report = report or CheckReporter(session_factory, engine, network).step
        self._awake = awake or KeepAwake(settings.keep_awake_command)
        self._backup_failure_mailed: date | None = None
        self._lock = Lock()
        self._last_poll = self._awake_since = clock()
        self._checks_done: datetime | None = None  # tamamlanan son planlı saat
        self._fx_done: datetime | None = None
        self._news_done: datetime | None = None
        self._waiting = ""  # aynı bekleme sebebi her dakika log'a yazılmasın

    def run_due(self) -> None:
        now = self._clock()
        if now - self._last_poll > SLEEP_GAP:
            self._awake_since = now
        self._last_poll = now
        if now - self._awake_since < SETTLE_TIME or not self._lock.acquire(blocking=False):
            return
        waiting = False
        try:
            self._send_mail(now)
            self._run(now)
            waiting = self._report_checks()
            self._back_up(now)  # en sonda: o günkü kontrolün sonuçları da yedeğe girsin
        except OperationalError:
            self._wait("veritabanına bağlanılamıyor")
        finally:
            if waiting:
                self._awake.hold()
            else:
                self._awake.release()
            self._lock.release()

    def _send_mail(self, now: datetime) -> None:
        if now < self._mail_after:
            return
        try:
            sent = self._mail(self._session_factory, now, self._network)
        except OperationalError:
            raise  # veritabanı kapalı: run_due bekler
        except Exception:  # alarm hatası fiyat kontrolünü engellemesin
            logger.exception("Alarm e-postaları gönderilirken beklenmeyen hata")
            sent = False
        if not sent:
            self._mail_after = now + MAIL_RETRY

    def _report_checks(self) -> bool:
        """True: özet için birazdan yeniden bakılacak."""
        if self._checks_done is None:
            return False
        try:
            return self._report(self._checks_done, self._clock())  # kontrol dakikalarca sürer: saat yeniden okunur
        except OperationalError:
            raise
        except Exception:  # özet hatası sonraki işleri engellemesin
            logger.exception("Kontrol özeti hazırlanırken beklenmeyen hata")
            return False

    def _back_up(self, now: datetime) -> None:
        if now < self._backup_after or not backup_due(self._settings, now.date()):
            return
        if self._backup(self._settings, now.date()):
            return
        self._backup_after = now + BACKUP_RETRY
        if self._backup_failure_mailed != now.date():
            self._backup_failure_mailed = now.date()
            notify_backup_failed(self._settings)

    def _wait(self, reason: str) -> None:
        if reason != self._waiting:
            logger.warning("Zamanlanmış işler bekliyor: %s. Düzelince yapılacak.", reason)
        self._waiting = reason

    def _pending_slot(self, times: list[tuple[int, int]], done: datetime | None, now: datetime) -> datetime | None:
        slot = latest_slot(times, now)
        if slot == done or next_slot(times, now) - now < NEXT_SLOT_MARGIN:
            return None
        return slot

    def _run(self, now: datetime) -> None:
        check_slot = self._pending_slot(self._check_times, self._checks_done, now)
        fx_slot = self._pending_slot(self._fx_times, self._fx_done, now)
        news_due = self._news_done is None or now - self._news_done >= NEWS_INTERVAL
        if check_slot is None and fx_slot is None and not news_due:
            return
        with self._session_factory() as db:
            db.execute(text("SELECT 1"))  # veritabanı kapalıyken sitelere boşuna istek atılmasın
            if check_slot is not None and not checkable_service_ids(db, not_checked_since=check_slot):
                self._checks_done, check_slot = check_slot, None  # hepsi o saatten sonra kontrol edilmiş
        if check_slot is None and fx_slot is None and not news_due:
            return
        if not self._network():
            self._wait("internet bağlantısı yok")
            return
        self._waiting = ""

        # Siteye istek atılmadan önce işaretlenir: hata olursa her dakika yeniden istenmesin
        if fx_slot is not None:
            self._fx_done = fx_slot
            try:
                self._fx(self._session_factory)
            except Exception:  # kur hatası fiyat kontrolünü engellemesin
                logger.exception("TCMB kuru alınırken beklenmeyen hata")
        if news_due:
            self._news_done = now
            try:
                if not self._news(self._session_factory, self._engine):
                    logger.warning("Haber sitelerinin hiçbiri okunamadı.")
            except Exception:
                logger.exception("Zam haberleri taranırken beklenmeyen hata")
        if check_slot is not None:
            self._checks_done = check_slot
            self._awake.hold()
            logger.info("%s kontrolü yapılıyor", check_slot.strftime("%d.%m.%Y %H:%M"))
            self._checks(self._session_factory, self._engine, not_checked_since=check_slot)
