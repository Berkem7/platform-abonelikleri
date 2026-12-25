"""Web sunucusunun bağlantı koruması: yarım bırakılan, çok yavaş veya çok sayıda bağlantı siteyi kilitleyemez.

uvicorn'da istek başlığı için süre ve boyut sınırı yoktur: birkaç yüz yarım bağlantı ("slowloris") bütün
bağlantı yerlerini doldurur, normal ziyaretçi hiç cevap alamaz. Bu sınıf her bağlantıya süre ve adres başına
sayı sınırı koyar. Kullanım: uvicorn --http app.server_guard:GuardedHttpProtocol (scripts/launchagents.py).
"""

from collections import Counter
from typing import ClassVar

from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol

from app.config import get_settings

MAX_HEADER_BYTES = 32 * 1024
MAX_CONNECTIONS = 2000  # bütün ziyaretçiler toplamı; süreç en fazla 4096 dosya açabilir
CHECK_EVERY = 2.0

HEADER, BODY, RESPONSE, IDLE = "header", "body", "response", "idle"
# Her aşama en çok kaç saniye sürebilir
LIMITS = {HEADER: 10.0, BODY: 60.0, RESPONSE: 60.0, IDLE: 30.0}
LONG_RESPONSE = 300.0  # sadece yönetimdeki "Şimdi kontrol et": resmi siteyi bekler


class GuardedHttpProtocol(HttpToolsProtocol):
    open_by_ip: ClassVar[Counter[str]] = Counter()

    def connection_made(self, transport) -> None:
        super().connection_made(transport)
        self._watch = None
        self._ip = self.client[0] if self.client else "?"
        self.open_by_ip[self._ip] += 1
        self._enter(HEADER)
        settings = get_settings()
        # Ara sunucu arkasında bütün ziyaretçiler tek adresten gelir; orada sayı sınırı ara sunucunun işidir
        per_ip = 0 if settings.client_ip_header else settings.max_connections_per_ip
        if (per_ip and self.open_by_ip[self._ip] > per_ip) or not self._make_room():
            transport.abort()
            return
        self._tick()

    def _make_room(self) -> bool:
        """Yer dolduysa yeni ziyaretçi değil, en uzun süredir hiçbir şey istemeden bekleyen bağlantı çıkarılır."""
        if len(self.connections) <= MAX_CONNECTIONS:
            return True
        waiting = [c for c in self.connections if c is not self and c._phase in (HEADER, IDLE) and not c.transport.is_closing()]
        if not waiting:
            return False
        min(waiting, key=lambda c: c._since).transport.abort()
        return True

    def connection_lost(self, exc: Exception | None) -> None:
        if self._watch is not None:
            self._watch.cancel()
        self.open_by_ip[self._ip] -= 1
        if self.open_by_ip[self._ip] <= 0:
            del self.open_by_ip[self._ip]
        super().connection_lost(exc)

    def _enter(self, phase: str) -> None:
        self._phase = phase
        self._since = self.loop.time()
        self._deadline = self._since + LIMITS[phase]
        self._header_bytes = 0

    def _tick(self) -> None:
        if self.loop.time() > self._deadline:
            self.transport.abort()
        else:
            self._watch = self.loop.call_later(CHECK_EVERY, self._tick)

    def data_received(self, data: bytes) -> None:
        if self._phase == IDLE:
            self._enter(HEADER)  # aynı bağlantıda yeni istek
        self._header_bytes += len(data)
        super().data_received(data)
        if self._phase == HEADER and self._header_bytes > MAX_HEADER_BYTES and not self.transport.is_closing():
            self.send_400_response("Request header too large.")

    def on_headers_complete(self) -> None:
        self._enter(BODY)
        super().on_headers_complete()

    def on_message_complete(self) -> None:
        super().on_message_complete()
        self._enter(IDLE if self.cycle.response_complete else RESPONSE)
        if self._phase == RESPONSE and self.scope["path"].startswith("/yonetim/kaynaklar/"):
            self._deadline = self._since + LONG_RESPONSE

    def on_response_complete(self) -> None:
        super().on_response_complete()
        if self._phase == RESPONSE and self.cycle.response_complete:
            self._enter(IDLE)
