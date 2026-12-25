"""Planlı kontrol bitince: okunamayan servislere aynı turda yeniden bakar, sonra tek özet e-posta gönderir.

App Store listeyi her açılışta değiştirebildiği için bir paket bir bakışta görünmeyip birazdan görünebilir. Okunamayan
servise LOOK_AGAIN_GAP arayla en çok EXTRA_LOOKS kez daha bakılır; engelleyen sitelere (elle kontrol) bakılmaz.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.scheduler.jobs import check_services
from app.services.check_summary import send_summary, summary_due, unread_services

logger = logging.getLogger("app.scheduler")

EXTRA_LOOKS = 2
LOOK_AGAIN_GAP = timedelta(minutes=2)  # kısa: bekleyen paket özet e-postayı geciktirmesin
MAIL_RETRY = timedelta(minutes=30)


class CheckReporter:
    def __init__(self, session_factory: sessionmaker, engine: Engine, network: Callable[[], bool], checks: Callable = check_services):
        self._session_factory, self._engine, self._network, self._checks = session_factory, engine, network, checks
        self._start_over(None)

    def _start_over(self, slot: datetime | None) -> None:
        self._slot, self._looks, self._wait_until, self._sent = slot, 0, None, False
        self._looking = False  # okunamayanlara yeniden bakmak için bekleniyor

    def step(self, slot: datetime, now: datetime) -> bool:
        """Her dakika çağrılır; slot: kontrolü yapılmış son planlı saat.

        True: birazdan yeniden bakılacak, bilgisayar o zamana kadar uyumasın.
        """
        if slot != self._slot:
            self._start_over(slot)
        if self._sent:
            return False
        if self._wait_until is not None and now < self._wait_until:
            return self._looking
        with self._session_factory() as db:
            due = summary_due(db, slot)
            db.commit()
        if not due:
            self._sent = True
            return False
        unread = self._unread(slot)
        if unread and self._looking:
            if not self._network():
                return False
            self._looks, self._looking = self._looks + 1, False
            self._checks(self._session_factory, self._engine, unread)
            unread = self._unread(slot)
        if unread and self._looks < EXTRA_LOOKS:
            self._looking, self._wait_until = True, now + LOOK_AGAIN_GAP
            logger.info("%d serviste okunamayan paket var; birazdan yeniden bakılacak", len(unread))
            return True
        self._looking, self._wait_until = False, now + MAIL_RETRY  # gönderilemezse bundan sonra yeniden denenir
        with self._session_factory() as db:
            self._sent = send_summary(db, slot)
            db.commit()
        return False

    def _unread(self, slot: datetime) -> list[tuple[int, str]]:
        with self._session_factory() as db:
            return unread_services(db, slot)
