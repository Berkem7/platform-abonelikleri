"""İstek yağmuru, yarım bağlantı ve sahte adres korumaları (app/shield.py, app/server_guard.py)."""

import asyncio
import gzip
import logging
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from app import server_guard, shield
from app.config import Settings, get_settings
from app.main import app
from app.server_guard import GuardedHttpProtocol
from app.watchdog import watch
from app.shield import PageCacheMiddleware, QuietFlood, RateLimitMiddleware, VisitorAddressMiddleware, client_key


class Site:
    """Kaç kez sayfa hazırlandığını sayan küçük ASGI uygulaması."""

    def __init__(self, status=200, headers=(), delay=0.0):
        self.calls, self.status, self.headers, self.delay = 0, status, list(headers), delay

    async def __call__(self, scope, receive, send):
        self.calls += 1
        number = self.calls
        await asyncio.sleep(self.delay)
        await send({"type": "http.response.start", "status": self.status, "headers": self.headers})
        await send({"type": "http.response.body", "body": f"sayfa {number}".encode()})


def scope(path="/", ip="10.0.0.1", method="GET", query=b"", host=b"localhost", headers=()):
    return {"type": "http", "method": method, "path": path, "query_string": query, "scheme": "http",
            "headers": [(b"host", host), *headers], "client": (ip, 1)}


async def ask(asgi, **kw):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await asgi(scope(**kw), receive, send)
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:]), dict(sent[0]["headers"])


@pytest.fixture
def clock(monkeypatch):
    now = {"t": 1_000_020.0}
    monkeypatch.setattr(shield.time, "time", lambda: now["t"])
    monkeypatch.setattr(shield.time, "monotonic", lambda: now["t"])
    return now


# ---------- İstek sınırı ----------


def test_flooding_address_is_blocked_and_others_are_not(clock, caplog):
    site = Site()
    guard = RateLimitMiddleware(site, per_minute=3)

    async def run():
        first = [(await ask(guard))[0] for _ in range(6)]
        other = (await ask(guard, ip="10.0.0.2"))[0]
        static = (await ask(guard, path="/static/css/site.css"))[0]
        clock["t"] += 60
        return first, other, static, (await ask(guard))[0]

    with caplog.at_level(logging.WARNING):
        first, other, static, later = asyncio.run(run())
    assert first == [200, 200, 200, 429, 429, 429]
    assert (other, static, later) == (200, 200, 200)
    assert site.calls == 6  # engellenen istek için sayfa hazırlanmaz
    assert len(caplog.records) == 1  # her istek için değil, dakikada bir satır


def test_blocked_response_is_turkish_and_says_when_to_retry(clock):
    guard = RateLimitMiddleware(Site(), per_minute=1)

    async def run():
        await ask(guard)
        return await ask(guard)

    status, body, headers = asyncio.run(run())
    assert status == 429 and "Çok fazla istek geldi" in body.decode()
    assert headers[b"retry-after"] == b"60" and headers[b"cache-control"] == b"no-store"


def test_one_person_with_many_ipv6_addresses_counts_once():
    assert client_key(scope(ip="2001:db8:1:2::1")) == client_key(scope(ip="2001:db8:1:2:ffff::9"))
    assert client_key(scope(ip="2001:db8:1:3::1")) != client_key(scope(ip="2001:db8:1:2::1"))
    assert client_key(scope(ip="::ffff:10.0.0.1")) == client_key(scope(ip="10.0.0.1"))


# ---------- Ziyaretçinin adresi ----------


def test_made_up_address_headers_are_not_believed():
    """Ayarda başlık adı yoksa: herkes X-Forwarded-For yazıp istek ve giriş sınırını aşabilirdi."""
    guard = VisitorAddressMiddleware(RateLimitMiddleware(Site(), per_minute=2))

    async def run():
        return [(await ask(guard, headers=[(b"x-forwarded-for", b"1.2.3.%d" % i), (b"x-real-ip", b"1.2.3.%d" % i)]))[0]
                for i in range(4)]

    assert asyncio.run(run()) == [200, 200, 429, 429]


def test_address_is_read_from_the_trusted_proxy():
    seen = []

    async def site(scope, receive, send):
        seen.append((scope["client"][0], scope["scheme"]))
        await Site()(scope, receive, send)

    guard = VisitorAddressMiddleware(site, header="X-Real-IP")

    async def run():
        await ask(guard, ip="100.64.0.1", headers=[(b"x-real-ip", b"203.0.113.9"), (b"x-forwarded-proto", b"https"),
                                                   (b"x-forwarded-for", b"6.6.6.6")])
        await ask(guard, ip="100.64.0.1", headers=[(b"x-real-ip", b"<script>"), (b"x-forwarded-proto", b"ftp")])
        await ask(guard, ip="100.64.0.1")

    asyncio.run(run())
    assert seen == [("203.0.113.9", "https"), ("100.64.0.1", "http"), ("100.64.0.1", "http")]


# ---------- Sayfa hafızası ----------


def test_same_page_is_built_once_even_when_asked_together():
    site = Site(delay=0.05)
    cache = PageCacheMiddleware(site, seconds=10)

    async def run():
        return await asyncio.gather(*[ask(cache, ip=f"10.0.0.{i}") for i in range(20)])

    assert {body for _, body, _ in asyncio.run(run())} == {b"sayfa 1"} and site.calls == 1


def test_page_is_refreshed_after_a_few_seconds(clock):
    site = Site()
    cache = PageCacheMiddleware(site, seconds=10)

    async def run():
        first = [await ask(cache), await ask(cache)]
        clock["t"] += 11
        return [body for _, body, _ in [*first, await ask(cache)]]

    assert asyncio.run(run()) == [b"sayfa 1", b"sayfa 1", b"sayfa 2"]


@pytest.mark.parametrize("site,request_args", [
    (Site(headers=[(b"set-cookie", b"form=x")]), {}),  # kişiye özel
    (Site(headers=[(b"cache-control", b"no-store")]), {}),
    (Site(status=404), {}),
    (Site(), {"path": "/yonetim/fiyatlar"}),
    (Site(), {"path": "/alarm"}),
    (Site(), {"method": "POST"}),
])
def test_private_pages_are_never_shared(site, request_args):
    cache = PageCacheMiddleware(site, seconds=10)

    async def run():
        await ask(cache, **request_args)
        await ask(cache, **request_args)

    asyncio.run(run())
    assert site.calls == 2


def test_page_is_not_shared_between_hosts_and_memory_is_bounded():
    site = Site()
    cache = PageCacheMiddleware(site, seconds=10, max_entries=5)

    async def run():
        await ask(cache, host=b"localhost")
        await ask(cache, host=b"127.0.0.1")
        assert site.calls == 2
        for i in range(30):
            await ask(cache, path=f"/servis-{i}")

    asyncio.run(run())
    assert len(cache._pages) == 5


def test_error_while_building_does_not_block_the_page():
    class Broken(Site):
        async def __call__(self, scope, receive, send):
            if not self.calls:
                self.calls += 1
                raise RuntimeError("bozuk")
            await super().__call__(scope, receive, send)

    cache = PageCacheMiddleware(Broken(), seconds=10)

    async def run():
        with pytest.raises(RuntimeError):
            await ask(cache)
        return await ask(cache)

    assert asyncio.run(run())[0] == 200


@pytest.mark.parametrize("path,query,builds", [
    ("/netflix", b"fbclid=%d", 1),  # tanınmayan ek
    ("/zamlar", b"utm_source=%d&donem=1-yil", 1),
    ("/zamlar", b"sayfa=%d", 5),  # gerçek seçenek
    ("/karsilastir", b"s=%d", 5),
])
def test_made_up_query_does_not_bypass_the_cache(path, query, builds):
    site = Site()
    cache = PageCacheMiddleware(site, seconds=10)

    async def run():
        for i in range(5):
            await ask(cache, path=path, query=query % i)

    asyncio.run(run())
    assert site.calls == builds


@pytest.mark.parametrize("failure", ["exception", "status"])
def test_last_good_page_is_shown_while_the_database_is_down(clock, failure):
    class Flaky(Site):
        broken = False

        async def __call__(self, scope, receive, send):
            if self.broken and failure == "exception":
                self.calls += 1
                raise RuntimeError("veritabanı yok")
            self.status = 503 if self.broken else 200
            await super().__call__(scope, receive, send)

    site = Flaky()
    cache = PageCacheMiddleware(site, seconds=10, keep_on_error=1000)

    async def run():
        await ask(cache)
        site.broken = True
        clock["t"] += 11
        together = await asyncio.gather(*[ask(cache) for _ in range(5)])
        calls = site.calls
        again = await ask(cache)  # bozukken her istekte veritabanı yoklanmaz
        assert site.calls == calls == 2
        site.broken = False
        clock["t"] += 11
        repaired = await ask(cache)
        site.broken = True
        clock["t"] += 1001  # çok eski sayfa gösterilmez
        if failure == "exception":
            with pytest.raises(RuntimeError):
                await ask(cache)
        else:
            assert (await ask(cache))[0] == 503
        return [*together, again], repaired

    old, repaired = asyncio.run(run())
    assert {(status, body) for status, body, _ in old} == {(200, b"sayfa 1")}
    assert repaired[1] == b"sayfa 3"


def test_cached_pages_are_compressed_and_answer_head():
    class Long(Site):
        async def __call__(self, scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": [
                (b"content-type", b"text/html; charset=utf-8"), (b"content-length", b"5000")]})
            await send({"type": "http.response.body", "body": b"a" * 5000})

    cache = PageCacheMiddleware(Long(), seconds=10)
    zipped = [(b"accept-encoding", b"gzip, br")]

    async def run():
        return await ask(cache, headers=zipped), await ask(cache), await ask(cache, method="HEAD")

    small, plain, head = asyncio.run(run())
    assert gzip.decompress(small[1]) == plain[1] == b"a" * 5000
    assert small[2][b"content-encoding"] == b"gzip" and small[2][b"content-length"] == str(len(small[1])).encode()
    assert plain[2][b"content-length"] == b"5000" and b"content-encoding" not in plain[2] and b"vary" in plain[2]
    assert head[0] == 200 and head[1] == b"" and head[2][b"content-length"] == b"5000"


def test_pages_with_secrets_are_not_compressed():
    with TestClient(app) as c:
        assert "content-encoding" not in c.get("/yonetim/giris").headers


# ---------- Uygulamaya takılı mı ----------


def test_layers_are_installed_in_the_right_order():
    names = [m.cls.__name__ for m in app.user_middleware]
    assert names[:4] == ["VisitorAddressMiddleware", "TrustedHostMiddleware", "RateLimitMiddleware", "PageCacheMiddleware"]


def test_unknown_host_is_rejected():
    with TestClient(app, base_url="http://kotu.example") as c:
        assert c.get("/gizlilik").status_code == 400


def test_site_url_host_is_always_allowed():
    s = Settings(_env_file=None, site_url="https://ornek.com.tr", allowed_hosts="localhost")
    assert s.allowed_host_list == ["localhost", "ornek.com.tr"]


def test_isolation_headers():
    with TestClient(app) as c:
        headers = c.get("/gizlilik").headers
    assert headers["cross-origin-opener-policy"] == headers["cross-origin-resource-policy"] == "same-origin"
    assert "strict-transport-security" not in headers  # yerelde http; site_url https olunca eklenir


def test_unexpected_error_shows_a_plain_turkish_page(monkeypatch):
    monkeypatch.setattr("app.routers.public.get_settings", lambda: 1 / 0)
    with TestClient(app, raise_server_exceptions=False) as c:
        res = c.get("/robots.txt")
    assert res.status_code == 500 and "Kısa bir sorun var" in res.text
    assert "ZeroDivision" not in res.text and "default-src 'none'" in res.headers["content-security-policy"]


def test_static_files_are_cached_and_compressed():
    with TestClient(app) as c:
        page = c.get("/gizlilik").text
        address = page.split('href="/static/css/site.css')[1].split('"')[0]
        css = c.get("/static/css/site.css" + address)
        assert css.headers["cache-control"].endswith("immutable") and css.headers["content-encoding"] == "gzip"
        assert css.headers["content-type"].startswith("text/css") and ":root" in css.text
        assert c.get("/static/css/site.css", headers={"accept-encoding": "identity"}).text == css.text
        assert c.get("/static/css/site.css").headers["cache-control"] == "no-cache"  # sürümsüz: her seferinde sorulur
        assert c.get("/static/css/site.css", headers={"if-none-match": css.headers["etag"]}).status_code == 304
        icon = c.get("/static/icon.svg")
        assert 'rel="icon"' in page and icon.headers["content-type"].startswith("image/svg+xml") and "<svg" in icon.text
        logo = c.get("/static/logos/netflix.png")
        assert logo.headers["cache-control"] == "public, max-age=86400" and "content-encoding" not in logo.headers
        assert c.get("/static/yok.css").status_code == 404


# ---------- Site donarsa ----------


def test_watchdog_restarts_only_a_frozen_site():
    given_up = threading.Event()

    async def healthy():
        stop = watch(asyncio.get_running_loop(), every=0.02, patience=3, give_up=given_up.set)
        await asyncio.sleep(0.4)
        stop.set()

    asyncio.run(healthy())
    assert not given_up.is_set()

    async def frozen():
        watch(asyncio.get_running_loop(), every=0.02, patience=3, give_up=given_up.set)
        time.sleep(0.5)  # olay döngüsünü bilerek kilitler

    asyncio.run(frozen())
    assert given_up.is_set()


def test_flood_does_not_fill_the_log():
    quiet = QuietFlood()

    def record(name, level, msg, *args):
        return logging.LogRecord(name, level, "", 0, msg, args, None)

    line = '%s - "%s %s HTTP/%s" %d'
    assert not quiet.filter(record("uvicorn.access", logging.INFO, line, "1", "GET", "/", "1.1", 429))
    assert quiet.filter(record("uvicorn.access", logging.INFO, line, "1", "GET", "/", "1.1", 200))
    bad = record("uvicorn.error", logging.WARNING, "Invalid HTTP request received.")
    assert quiet.filter(bad) and not quiet.filter(bad)
    error = record("uvicorn.error", logging.ERROR, "hata")
    assert quiet.filter(error) and quiet.filter(error)  # gerçek hatalar hep yazılır


# ---------- Bağlantı koruması (gerçek sunucu) ----------


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(server_guard, "CHECK_EVERY", 0.05)
    monkeypatch.setattr(server_guard, "LIMITS", {"header": 0.4, "body": 0.4, "response": 5.0, "idle": 5.0})
    monkeypatch.setattr(get_settings(), "max_connections_per_ip", 8)

    async def site(scope, receive, send):
        size, more = 0, True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            size += len(message.get("body", b""))
            more = message.get("more_body", False)
        if scope["path"] == "/yavas":
            await asyncio.sleep(0.8)  # hazırlanması uzun süren sayfa kesilmemeli
        body = str(size).encode()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    sock = socket.create_server(("127.0.0.1", 0))
    runner = uvicorn.Server(uvicorn.Config(site, http=GuardedHttpProtocol, ws="none", lifespan="off", log_level="critical"))
    thread = threading.Thread(target=runner.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    for _ in range(100):
        if runner.started:
            break
        time.sleep(0.02)
    yield sock.getsockname()
    runner.should_exit = True
    thread.join(5)
    assert not GuardedHttpProtocol.open_by_ip  # kapanan her bağlantı sayaçtan düşer


def connect(address, data=b""):
    s = socket.create_connection(address, timeout=3)
    s.sendall(data)
    return s


def answer(s) -> bytes:
    data = b""
    try:
        while chunk := s.recv(65536):
            data += chunk
            if b"\r\n\r\n" in data:
                break
    except ConnectionError:
        pass
    return data


GET = b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n"


def test_half_open_requests_are_dropped(server):
    slow = connect(server, b"GET / HTTP/1.1\r\nHost: localhost\r\n")
    silent = connect(server)
    started = time.time()
    assert answer(slow) == b"" and answer(silent) == b""  # cevap verilmeden kapatıldı
    assert time.time() - started < 2
    assert b"200 OK" in answer(connect(server, GET))


def test_slow_form_body_is_dropped(server):
    s = connect(server, b"POST / HTTP/1.1\r\nHost: localhost\r\nContent-Length: 1000\r\n\r\nabc")
    assert answer(s) == b""


def test_normal_and_slowly_built_pages_still_work(server):
    s = connect(server, GET)
    assert b"200 OK" in answer(s)
    time.sleep(0.6)  # sonraki sayfaya geçmeden bekleyen ziyaretçi
    s.sendall(b"POST / HTTP/1.1\r\nHost: localhost\r\nContent-Length: 3\r\n\r\nabc")
    assert answer(s).endswith(b"3")
    assert b"200 OK" in answer(connect(server, b"GET /yavas HTTP/1.1\r\nHost: localhost\r\n\r\n"))


def test_endless_header_is_refused(server):
    s = connect(server, b"GET / HTTP/1.1\r\nHost: localhost\r\n")
    sent = 0
    with pytest.raises((ConnectionError, TimeoutError)):
        for _ in range(500):
            s.sendall(b"X-A: " + b"a" * 20_000 + b"\r\n")
            sent += 20_000
            time.sleep(0.002)
    assert sent < 5_000_000


def test_full_server_drops_the_oldest_waiting_connection_not_the_visitor(server, monkeypatch):
    monkeypatch.setattr(server_guard, "MAX_CONNECTIONS", 4)
    monkeypatch.setitem(server_guard.LIMITS, "header", 5.0)
    waiting = []
    for _ in range(4):
        waiting.append(connect(server, b"GET / HTTP/1.1\r\n"))
        time.sleep(0.03)
    assert b"200 OK" in answer(connect(server, GET))
    assert answer(waiting[0]) == b""  # en eski bekleyen kapatıldı


def test_one_address_cannot_take_all_connections(server):
    sockets = [connect(server) for _ in range(8)]
    time.sleep(0.1)
    assert answer(connect(server, GET)) == b""  # dokuzuncu bağlantı reddedilir
    for s in sockets:
        s.close()
    time.sleep(0.2)
    assert b"200 OK" in answer(connect(server, GET))
