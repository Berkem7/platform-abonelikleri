"""İstek yağmuruna karşı iki katman: adres başına dakikalık sınır ve çok kısa süreli sayfa hafızası.

Sınırı aşan adrese sayfa hazırlanmaz, kısa bir 429 cevabı gider. Herkese açık sayfalar birkaç saniye hafızada
tutulur: aynı sayfayı aynı anda binlerce kişi istese de veritabanına bir kez gidilir. Sayaçlar ve hafıza bellektedir.
"""

import asyncio
import gzip
import ipaddress
import logging
import time
from collections import Counter
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode

logger = logging.getLogger("app.shield")

WINDOW = 60  # saniye
MAX_TRACKED = 50_000  # sayacı tutulan en çok adres; bellek dolmasın
STATIC_FACTOR = 15  # bir sayfa açılışı onlarca logo ister: dosya sınırı sayfa sınırının katıdır

_BLOCKED = (
    '<!doctype html><html lang="tr"><meta charset="utf-8"><title>Çok fazla istek</title>'
    "<h1>Çok fazla istek geldi</h1><p>Bir dakika bekleyip sayfayı yenileyin.</p></html>"
).encode()


def client_key(scope) -> str:
    """Ziyaretçinin adresi. IPv6'da bir kişiye milyarlarca adres düşer: ilk 64 bit tek kişi sayılır."""
    host = scope["client"][0] if scope.get("client") else "?"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if ip.version == 4:
        return host
    return str(ip.ipv4_mapped or ipaddress.ip_network((ip, 64), strict=False))


class VisitorAddressMiddleware:
    """Site bir ara sunucunun (Railway, Cloudflare) arkasındaysa ziyaretçinin gerçek adresini onun başlığından alır.

    Başlık adı ayarda yazmıyorsa hiçbir "X-Forwarded-…" başlığına inanılmaz: yoksa herkes her istekte başka adres
    uydurup istek ve giriş sınırlarını aşardı. Bu yüzden uvicorn'un kendi --proxy-headers özelliği de kapalıdır.
    """

    def __init__(self, app, header: str = ""):
        self.app, self.header = app, header.lower().encode()

    async def __call__(self, scope, receive, send):
        if self.header and scope["type"] == "http":
            headers = dict(scope["headers"])
            try:
                address = str(ipaddress.ip_address(headers.get(self.header, b"").decode("latin-1").strip()))
            except ValueError:
                pass  # ara sunucunun kendi sağlık kontrolü bu başlığı göndermeyebilir
            else:
                scope = dict(scope, client=(address, 0))
            if (scheme := headers.get(b"x-forwarded-proto", b"").decode("latin-1").strip()) in ("http", "https"):
                scope = dict(scope, scheme=scheme)
        await self.app(scope, receive, send)


class RateLimitMiddleware:
    def __init__(self, app, per_minute: int):
        self.app = app
        self.limits = {"page": per_minute, "static": per_minute * STATIC_FACTOR}
        self._window = 0
        self._counts: Counter[tuple[str, str]] = Counter()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        window = int(time.time()) // WINDOW
        if window != self._window or len(self._counts) > MAX_TRACKED:
            self._window = window
            self._counts.clear()
        kind = "static" if scope["path"].startswith("/static/") else "page"
        key = (client_key(scope), kind)
        self._counts[key] += 1
        if self._counts[key] <= self.limits[kind]:
            return await self.app(scope, receive, send)
        if self._counts[key] == self.limits[kind] + 1:  # dakikada bir satır: günlük dosyası şişmesin
            logger.warning("İstek sınırı aşıldı, bu dakika engellendi: %s", key[0])
        wait = WINDOW - int(time.time()) % WINDOW
        await send({"type": "http.response.start", "status": 429, "headers": [
            (b"content-type", b"text/html; charset=utf-8"), (b"content-length", str(len(_BLOCKED)).encode()),
            (b"retry-after", str(wait).encode()), (b"cache-control", b"no-store"), (b"connection", b"close"),
            (b"content-security-policy", b"default-src 'none'"), (b"x-content-type-options", b"nosniff"),
        ]})
        await send({"type": "http.response.body", "body": _BLOCKED})


@dataclass(frozen=True)
class SavedPage:
    built: float
    headers: list[tuple[bytes, bytes]]
    body: bytes
    packed: bytes | None  # gzip hâli; metin olmayan cevapta yok

    def messages(self, scope) -> list[dict]:
        accepted = dict(scope["headers"]).get(b"accept-encoding", b"").lower()
        body, headers = self.body, list(self.headers)
        if self.packed is not None:
            headers.append((b"vary", b"accept-encoding"))
            if b"gzip" in accepted:
                body = self.packed
                headers.append((b"content-encoding", b"gzip"))
        headers.append((b"content-length", str(len(body)).encode()))
        return [{"type": "http.response.start", "status": 200, "headers": headers},
                {"type": "http.response.body", "body": b"" if scope["method"] == "HEAD" else body}]


class PageCacheMiddleware:
    """Herkese aynı görünen sayfalar. Cookie veren veya "no-store" diyen cevap hiç saklanmaz.

    - Aynı sayfayı aynı anda binlerce kişi istese de bir kez hazırlanır.
    - Sayfa hazırlanamazsa (ör. veritabanı durduysa) son iyi hâli gösterilmeye devam eder: site açık kalır.
    - Adresteki tanınmayan ekler (?fbclid=…) atılır; rastgele eklerle hafıza boşa çıkarılamaz.
    - Sıkıştırma sadece burada yapılır: cookie veya gizli anahtar taşıyan sayfalar sıkıştırılmaz (BREACH).
    """

    SKIP = ("/static/", "/yonetim", "/alarm", "/bildir", "/bize-ulasin", "/eksik-abonelik", "/saglik", "/ara")
    PARAMS = {"/": ("sirala",), "/zamlar": ("donem", "kategori", "sayfa"), "/karsilastir": ("s",)}
    TEXT = (b"text/", b"application/json", b"application/xml")

    def __init__(self, app, seconds: float, max_entries: int = 300, max_body: int = 2 * 1024 * 1024,
                 keep_on_error: float = 24 * 3600):
        self.app, self.seconds, self.max_entries, self.max_body = app, seconds, max_entries, max_body
        self.keep_on_error = keep_on_error
        self._pages: dict[tuple, tuple[float, SavedPage]] = {}
        self._running: dict[tuple, asyncio.Future] = {}

    def _known_query(self, scope) -> bytes:
        path = scope["path"]
        known = ("kanal",) if path.startswith("/kategori/") else self.PARAMS.get(path.rstrip("/") or "/", ())
        if not known or not scope["query_string"]:
            return b""
        try:
            pairs = parse_qsl(scope["query_string"].decode("latin-1"), max_num_fields=20)
        except ValueError:  # yüzlerce ek: hiçbiri dikkate alınmaz
            return b""
        return urlencode([(k, v) for k, v in pairs if k in known]).encode()

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope["method"] not in ("GET", "HEAD") or self.seconds <= 0
                or scope["path"].startswith(self.SKIP)):
            return await self.app(scope, receive, send)
        query = self._known_query(scope)
        inner = dict(scope, method="GET", query_string=query)
        if len(query) > 200:
            return await self.app(inner, receive, send)
        # Adres (Host) farklıysa ayrı saklanır; kapı numarası (localhost:8000) sayılmaz
        host = dict(scope["headers"]).get(b"host", b"").lower().split(b":")[0]
        key = (host, scope["path"], query)
        saved = self._pages.get(key)
        if saved and saved[0] > time.monotonic():
            messages = saved[1].messages(scope)
        elif key in self._running:  # aynı sayfa şu an hazırlanıyor: onu bekle, ikinci kez hazırlama
            page = await asyncio.shield(self._running[key])
            if page is None:
                return await self.app(inner, receive, send)
            messages = page.messages(scope)
        else:
            messages = await self._build(key, inner, scope)
        for message in messages:
            await send(message)

    async def _build(self, key: tuple, inner, scope) -> list[dict]:
        future = self._running[key] = asyncio.get_running_loop().create_future()
        messages: list[dict] = []
        page = None
        asked = False

        async def receive():
            nonlocal asked
            if asked:  # ilk isteyen vazgeçse de sayfa hazırlanır, bekleyenler var
                await asyncio.Event().wait()
            asked = True
            return {"type": "http.request", "body": b"", "more_body": False}

        async def collect(message):
            messages.append(message)

        try:
            try:
                await self.app(inner, receive, collect)
            except Exception:
                page = self._last_good(key)
                if page is None:
                    raise
                logger.exception("Sayfa hazırlanamadı, son iyi hâli gösteriliyor: %s", key[1])
            else:
                if messages and messages[0].get("status", 500) >= 500:
                    page = self._last_good(key)
                elif self._storable(messages):
                    page = self._pack(messages)
            if page is not None:
                self._pages.pop(key, None)
                while len(self._pages) >= self.max_entries:
                    self._pages.pop(next(iter(self._pages)))
                self._pages[key] = (time.monotonic() + self.seconds, page)
        finally:
            del self._running[key]
            future.set_result(page)
        return page.messages(scope) if page is not None else messages

    def _last_good(self, key: tuple) -> SavedPage | None:
        saved = self._pages.get(key)
        return saved[1] if saved and time.monotonic() - saved[1].built < self.keep_on_error else None

    def _pack(self, messages: list[dict]) -> SavedPage:
        body = b"".join(m.get("body", b"") for m in messages)
        headers = [(k, v) for k, v in messages[0]["headers"] if k.lower() != b"content-length"]
        kind = next((v for k, v in headers if k.lower() == b"content-type"), b"")
        packed = gzip.compress(body, 6) if kind.startswith(self.TEXT) and len(body) > 500 else None
        return SavedPage(time.monotonic(), headers, body, packed)

    def _storable(self, messages: list[dict]) -> bool:
        if not messages or messages[0].get("status") != 200:
            return False
        headers = {name.lower(): value for name, value in messages[0]["headers"]}
        if b"set-cookie" in headers or b"no-store" in headers.get(b"cache-control", b""):
            return False
        return sum(len(m.get("body", b"")) for m in messages) <= self.max_body


class QuietFlood(logging.Filter):
    """Saldırıda günlük dosyası diski doldurmasın: engellenen istekler ve art arda aynı uyarılar yazılmaz."""

    def __init__(self, every: float = 10):
        super().__init__()
        self.every = every
        self._last: tuple[str, float] = ("", 0.0)

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "uvicorn.access":
            return not (isinstance(record.args, tuple) and record.args and record.args[-1] == 429)
        if record.levelno != logging.WARNING:
            return True
        text, now = record.getMessage(), time.monotonic()
        if text == self._last[0] and now - self._last[1] < self.every:
            return False
        self._last = (text, now)
        return True
