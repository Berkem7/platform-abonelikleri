"""Planlı kontrol bitince: okunamayan servislere aynı turda yeniden bakar, sonra tek özet e-posta gönderir.

Okunamayan servise en çok dört kez daha bakılır (LOOK_AGAIN). İlki 2 dakika sonradır: kısa süreli site hataları çoğunlukla
o arada düzelir. Apple eksik paket listesini 15 dakika hafızasında tuttuğu için App Store'a o turda bakılmaz; sonraki
bakışlar bu süreden uzundur ve her birinde liste yenilenmiş olur. Engelleyen sitelere (elle kontrol) hiç bakılmaz.
Hepsi okununca beklenmeden, okunamayan kalırsa en geç bir saat içinde e-posta gider.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.fetchers import get_fetcher
from app.fetchers.app_store import CACHE_TIME, AppStorePage
from app.scheduler.jobs import check_services
from app.services.check_summary import send_summary, summary_due, unread_services

logger = logging.getLogger("app.scheduler")

SHORT_GAP = timedelta(minutes=2)
LONG_GAP = CACHE_TIME + timedelta(minutes=1)
LOOK_AGAIN = (SHORT_GAP, LONG_GAP, LONG_GAP, LONG_GAP)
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
            self._checks(self._session_factory, self._engine, self._worth_a_look(unread))
            self._looks, self._looking = self._looks + 1, False
            unread = self._unread(slot)
        if unread and self._looks == 0 and not self._worth_a_look(unread):
            self._looks = 1  # sadece App Store kaldı: kısa bakış atlanır
        if unread and self._looks < len(LOOK_AGAIN):
            self._looking, self._wait_until = True, now + LOOK_AGAIN[self._looks]
            logger.info("%d serviste okunamayan paket var; birazdan yeniden bakılacak", len(unread))
            return True
        self._looking, self._wait_until = False, now + MAIL_RETRY  # gönderilemezse bundan sonra yeniden denenir
        with self._session_factory() as db:
            self._sent = send_summary(db, slot)
            db.commit()
        return False

    def _worth_a_look(self, unread: list[tuple[int, str]]) -> list[tuple[int, str]]:
        if LOOK_AGAIN[self._looks] > CACHE_TIME:
            return unread
        return [(service_id, slug) for service_id, slug in unread if not isinstance(get_fetcher(slug), AppStorePage)]

    def _unread(self, slot: datetime) -> list[tuple[int, str]]:
        with self._session_factory() as db:
            return unread_services(db, slot)
