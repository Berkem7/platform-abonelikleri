"""JavaScript ile yüklenen resmi sayfaları görünmez bir tarayıcıda açar (Playwright).

Diğer isteklerle aynı kurallar geçerlidir (bkz. base.PageClient): robots.txt izin vermiyorsa sayfa açılmaz, sayfanın
kendi yaptığı istekler de robots.txt'ye göre süzülür, User-Agent'ta kim olduğumuz yazar. Tarayıcı kendini insan gibi
göstermeye çalışmaz; site engellerse ısrar edilmez. Reklam/ölçüm siteleri, resim ve yazı tipleri hiç istenmez.
"""

import re
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import Error, Route, TimeoutError, sync_playwright

from app.config import get_settings

OPEN_TIMEOUT = 30_000  # ms; sayfanın açılması
READY_TIMEOUT = 20_000  # ms; fiyatın görünmesi
SKIPPED_TYPES = {"image", "media", "font"}
CHECKED_TYPES = {"document", "xhr", "fetch"}  # sayfanın veri istekleri; robots.txt'ye tek tek sorulur
KEPT_HEADERS = ("cf-mitigated", "retry-after")


def same_site(url: str, page_url: str) -> bool:
    """grok.com ↔ cdn.grok.com gibi aynı alan adının parçaları."""
    host, own = urlsplit(url).hostname or "", ".".join((urlsplit(page_url).hostname or "").split(".")[-2:])
    return host == own or host.endswith(f".{own}")


def render(url: str, headers: dict[str, str], ready: re.Pattern[str], allowed: Callable[[str], bool]) -> httpx.Response:
    """Sayfayı açar, `ready` kalıbı görününce HTML'ini döndürür. Tarayıcı ve ağ hataları httpx.TransportError olur."""

    def guard(route: Route) -> None:
        request = route.request
        if request.resource_type in SKIPPED_TYPES or not same_site(request.url, url):
            return route.abort()
        try:
            permitted = request.resource_type not in CHECKED_TYPES or allowed(request.url)
        except Exception:  # robots.txt alınamadı: istek yapılmaz
            permitted = False
        return route.continue_() if permitted else route.abort()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                channel=get_settings().browser_channel or None, headless=True,
                chromium_sandbox=get_settings().browser_sandbox,  # Playwright kendiliğinden kapatır; dış sayfa açtığımız için açık
            )
            try:
                page = browser.new_context(
                    user_agent=headers["User-Agent"], locale="tr-TR", timezone_id="Europe/Istanbul",
                    extra_http_headers={"Accept-Language": headers["Accept-Language"]}, service_workers="block",
                ).new_page()
                page.route("**/*", guard)
                response = page.goto(url, wait_until="domcontentloaded", timeout=OPEN_TIMEOUT)
                if response is None:
                    raise httpx.ConnectError("Tarayıcı sayfadan yanıt almadı.")
                if response.status == 200:
                    try:
                        page.get_by_text(ready).first.wait_for(state="attached", timeout=READY_TIMEOUT)
                    except TimeoutError:
                        pass  # fiyat görünmedi: okuyucu bulamaz ve kontrol başarısız olur, tahmin edilmez
                kept = {name: response.headers[name] for name in KEPT_HEADERS if name in response.headers}
                return httpx.Response(response.status, headers=kept, text=page.content(), request=httpx.Request("GET", page.url))
            finally:
                browser.close()
    except Error as exc:
        raise httpx.ConnectError(f"Tarayıcı sayfayı açamadı: {str(exc).splitlines()[0]}") from exc
