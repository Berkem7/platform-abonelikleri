"""Fiyat okuyucuların ortak altyapısı.

Kurallar:
- Sadece resmi kaynaklar. Her sayfa bir kontrolde en fazla 1 kez istenir; ağ hatası veya
  5xx olursa en fazla 2 tekrar, aralarında bekleme olur.
- robots.txt'ye uyulur. User-Agent'ta site adı ve iletişim e-postası yazar.
- CAPTCHA, bot koruması veya engel (401/403) asla aşılmaya çalışılmaz: tekrar denenmez,
  sonuç "engellendi" olur ve servis elle kontrole alınır.
- Aynı siteye arka arkaya istek atılmaz. "Yavaşla" cevabında (429) sitenin istediği kadar beklenip bir kez daha
  denenir; yine 429 gelirse o turda o siteden başka sayfa istenmez. Bu geçicidir, servis elle kontrole alınmaz.
- Okunamayan fiyat tahmin edilmez. Okuyucu hiçbir fiyatı onaylayamaz; sadece sonuç döndürür.
"""

import json
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app import evidence
from app.config import get_settings
from app.evidence import EVIDENCE_DIR
from app.fetchers import browser
from app.fetchers.tls import ssl_context
from app.models.enums import Channel, Currency, Period, SourceType
from app.timeutil import to_istanbul

ROBOTS_AGENT = "PlatformAbonelikleri"
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
MAX_PAGE_BYTES = 25 * 1024 * 1024  # açılmış hâliyle; en büyük resmi sayfa birkaç MB
MAX_PAGE_SECONDS = 90.0  # damla damla gelen sayfa kontrolü saatlerce bekletmesin
MAX_RETRIES = 2
RETRY_WAITS = (2.0, 5.0)  # saniye
SUSPICIOUS_INCREASE = Decimal("0.60")  # %60'tan büyük artış şüpheli
CDX_URL = "https://web.archive.org/cdx/search/cdx"  # Internet Archive'ın resmi kopya listesi
HOST_GAP = 3.0  # saniye; aynı siteye iki istek arası en az bu kadar beklenir (47 paket App Store'dan okunur)
COPY_GAP = 4.0  # Internet Archive için aynı bekleme
SLOW_DOWN_WAIT = 60.0  # 429'da site süre yazmadıysa
SLOW_DOWN_LIMIT = 120.0  # site bundan uzun süre isterse beklenmez, o turda bir daha istenmez
COPY_MAX_AGE = timedelta(days=60)  # bundan eski kopya güncel fiyat sayılmaz

# Bot koruması / doğrulama sayfası işaretleri (200 dönse bile)
_CHALLENGE_MARKERS = (
    "cf-browser-verification",
    "/cdn-cgi/challenge-platform",
    "cf-chl-",
    "_cf_chl_opt",
    "px-captcha",
    # Not: g-recaptcha / h-captcha normal sayfalardaki formlarda da bulunur; engel sayılmaz
    "verify you are a human",
    "robot olmadığınızı",
    "unusual traffic",
    "the requested url was rejected",  # F5 güvenlik duvarı ("Request Rejected"), HTTP 200 ile döner
)


# ---------- Hatalar ----------


class FetchError(Exception):
    """Sayfa alınamadı veya okunamadı. Fiyat tahmin edilmez, yayındaki fiyat aynen kalır."""

    kind = "failed"


class BlockedError(FetchError):
    """Site engelledi veya doğrulama istedi. Aşılmaya çalışılmaz; servis elle kontrole alınır."""

    kind = "blocked"


class RateLimitedError(FetchError):
    """Site yavaşlamamızı istedi (HTTP 429). Geçicidir; sonraki kontrolde yeniden denenir."""


class RobotsDisallowedError(FetchError):
    kind = "robots"


class ParseError(FetchError):
    """Sayfa alındı ama beklenen fiyat yapısı bulunamadı (sayfa yapısı değişmiş olabilir)."""


class NotListedError(ParseError):
    """App Store bu açılışta paketi listelemedi. Listesi her açılışta değişen uygulamalarda tek başına sorun değildir."""


class CopyUnavailableError(NotListedError):
    """Internet Archive şu an yanıt vermedi. Geçici sayılır; servis elle kontrole alınmaz."""


# ---------- Veri tipleri ----------


@dataclass(frozen=True)
class FetchResult:
    """Okuyucunun sayfadan okuduğu tek bir fiyat."""

    plan_key: str
    amount: Decimal
    currency: Currency
    period: Period
    raw_snippet: str
    page_url: str


@dataclass(frozen=True)
class PlanSpec:
    """Okuyucunun bir sayfa etiketini bizim paketimize eşlemesi."""

    key: str
    name: str  # plans.name (veritabanındaki paket adı)
    period: Period
    channel: Channel = Channel.WEB
    currency: Currency = Currency.TRY


@dataclass(frozen=True)
class Page:
    url: str
    status: int
    text: str
    fetched_at: datetime


# ---------- Okuyucu arayüzü ----------


class Fetcher(ABC):
    service_slug: str
    url: str
    plans: tuple[PlanSpec, ...]
    source_type: SourceType = SourceType.OFFICIAL_PAGE
    # Çok sayfalı okuyucu: ana sayfaya ek resmi sayfalar. Her sayfa kontrol başına en fazla bir kez
    # istenir, her birinin kanıtı ayrı saklanır; biri okunamazsa kontrolün tamamı başarısız olur.
    extra_urls: tuple[str, ...] = ()
    # extra_urls içinden, okunamasa da diğer sayfaların fiyatlarını durdurmayan sayfa → oradan okunan paketler
    optional_pages: dict[str, tuple[str, ...]] = {}
    # Programlara kapalı resmi sayfa → oradan okunan paketler. Sayfanın kendisi HİÇ istenmez; Internet Archive'daki
    # en yeni kopyası okunur ve pages'in sonuna eklenir. Okunan fiyat o kopyanın gününe aittir (copy_times).
    archived_pages: dict[str, tuple[str, ...]] = {}
    # JavaScript ile yüklenen sayfa → fiyat göründü demek olan kalıp. Bu sayfalar tarayıcıda açılır (browser.py)
    rendered: dict[str, re.Pattern[str]] = {}
    # Veri adresi → aynı fiyatın insan gözüyle görüldüğü resmi sayfa (kaynak linki olarak bu gösterilir)
    public_pages: dict[str, str] = {}
    # Fiyatı giriş isteyen paketler: fiyat okunamaz ve tahmin edilmez, ama teklifin sürdüğüne herkese açık
    # resmi sayfadan bakılır (offer_seen). Bunlar plans'a yazılmaz.
    offer_plans: tuple[PlanSpec, ...] = ()

    @abstractmethod
    def parse(self, html: str, url: str) -> list[FetchResult]:
        """Sayfadan fiyatları okur. Yapı bulunamazsa ParseError fırlatır; asla tahmin etmez."""

    def source_type_for(self, page_url: str) -> SourceType:
        """Fiyatın okunduğu sayfaya göre kaynak türü: App Store Türkiye sayfası ve arşiv kopyası ayrı türdür."""
        special = {"apps.apple.com": SourceType.APP_STORE, "web.archive.org": SourceType.ARCHIVE}
        return special.get(urlsplit(page_url).netloc, self.source_type)

    def public_url(self, page_url: str) -> str:
        return self.public_pages.get(page_url, page_url)

    @property
    def urls(self) -> tuple[str, ...]:
        return tuple(u for u in (self.url, *self.extra_urls) if u not in self.archived_pages)

    def parse_pages(self, pages: list[tuple[str, str]]) -> list[FetchResult]:
        """Tüm sayfalar (url, html) sırayla; varsayılan: sadece ana sayfa. Çok sayfalılar geçersiz kılar."""
        url, html = pages[0]
        return self.parse(html, url)

    def linked_url(self, html: str) -> str | None:
        """Ana sayfanın yazıları ayrı bir dosyadaysa o dosyanın adresi; dosya pages'in sonuna eklenir."""
        return None

    def trim_linked(self, text: str) -> str:
        return text

    def trim_page(self, url: str, text: str) -> str:
        """Çok büyük sayfanın sadece ilgili bölümü saklanıp okunacaksa o bölüm."""
        return text

    def offer_seen(self, key: str, problem: str = "") -> None:
        """offer_plans paketine bakıldı; problem doluysa teklif değişmiş olabilir."""
        if not hasattr(self, "offers"):
            self.offers: dict[str, str] = {}
        self.offers[key] = problem

    def other_view(self, missing: list[PlanSpec]) -> str | None:
        """Okunamayan paketler için aynı kontrolde bir kez bakılacak ikinci resmi sayfa (ör. App Store'un Türkçe görünümü)."""
        return None

    def parse_other_view(self, pages: list[tuple[str, str]], keys: set[str], strict: bool) -> list[FetchResult]:
        """pages'in sonuna eklenen ikinci sayfayla sadece eksik paketleri (keys) okur.

        strict: ilk sayfalar çelişkili fiyat verdi; ikinci sayfa tek başına yeterli sayılmaz.
        """
        return []

    def spec(self, key: str) -> PlanSpec:
        return next(p for p in self.plans if p.key == key)

    def skip(self, key: str, reason: str) -> None:
        """Paket bilerek okunmadı (ör. kampanya); kontrol raporunda bu sebep görünür."""
        if not hasattr(self, "skip_reasons"):
            self.skip_reasons: dict[str, str] = {}
        self.skip_reasons.setdefault(key, reason)

    def page_error(self, url: str, error: "FetchError") -> None:
        """İsteğe bağlı ek sayfa okunamadı: diğer sayfaların fiyatları yine okunur."""
        if not hasattr(self, "page_errors"):
            self.page_errors: dict[str, FetchError] = {}
        self.page_errors[url] = error

    def parse_optional(self, parse: Callable[[str, str], list[FetchResult]], page: tuple[str, str]) -> list[FetchResult]:
        url, html = page
        if not html:  # sayfa alınamadı veya istenmedi (run_fetcher)
            return []
        try:
            return parse(html, url)
        except ParseError as exc:
            self.page_error(url, exc)
            return []


# ---------- Yardımcılar ----------


def user_agent() -> str:
    settings = get_settings()
    if not settings.contact_email:
        raise FetchError("CONTACT_EMAIL .env'de tanımlı değil: iletişim bilgisi olmadan sitelere istek atılmaz.")
    return f"{ROBOTS_AGENT}-FiyatKontrol/1.0 (+{settings.site_url}; {settings.contact_email})"


def default_headers() -> dict[str, str]:
    return {
        "User-Agent": user_agent(),
        "Accept-Language": "tr-TR,tr;q=0.9",
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    }


def parse_tr_amount(text: str) -> Decimal:
    """Sayfadaki Türk biçimli tutar: '1.699,99 TL' / '₺49,99' / '115 TL' → Decimal. Belirsizse hata."""
    cleaned = re.sub(r"[^\d.,]", "", text)
    if not cleaned:
        raise ParseError(f"Tutar bulunamadı: {text!r}")
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif cleaned.count(".") == 1 and len(cleaned.split(".")[1]) == 3:
        cleaned = cleaned.replace(".", "")  # '1.699' binlik ayırıcı
    try:
        amount = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ParseError(f"Tutar anlaşılamadı: {text!r}") from exc
    if amount <= 0 or amount.as_tuple().exponent < -2:
        raise ParseError(f"Geçersiz tutar: {text!r}")
    return amount.quantize(Decimal("0.01"))


def snippet(text: str, limit: int = 300) -> str:
    return " ".join(text.split())[:limit]


# Cloudflare bu betiği normal açılan sayfalara da ekler; tek başına engel değildir
_CF_PASSIVE_SCRIPT = re.compile(r"/cdn-cgi/challenge-platform/(?:h/\w+/)?scripts/jsd/")


def looks_like_challenge(text: str) -> bool:
    lowered = _CF_PASSIVE_SCRIPT.sub("", text[:200_000].lower())
    return any(marker in lowered for marker in _CHALLENGE_MARKERS)


# ---------- Sayfa isteği ----------


class PageClient:
    """robots.txt'ye uyan, engel görünce duran, sınırlı tekrar yapan istemci."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] | None = None,
        render: Callable[..., httpx.Response] | None = None,
    ):
        self._client = client or httpx.Client(
            timeout=TIMEOUT, follow_redirects=True, max_redirects=5, verify=ssl_context()
        )
        self._sleep = sleep
        self._now = now or (lambda: datetime.now().astimezone())
        self._render = render or browser.render
        self._robots: dict[str, RobotFileParser | None | FetchError] = {}
        self._pages: dict[str, Page] = {}  # aynı turda iki servisin ortak sayfası bir kez istenir
        self._last_request: dict[str, float] = {}  # site → son isteğin anı
        self._slowed: set[str] = set()  # bu turda ikinci kez "yavaşla" diyen siteler

    def close(self) -> None:
        self._client.close()

    def _download(self, url: str, headers: dict[str, str]) -> httpx.Response:
        """Sayfayı parça parça indirir; çok büyük veya bitmeyen cevap yarıda bırakılır."""
        started = time.monotonic()
        body = bytearray()
        with self._client.stream("GET", url, headers=headers) as res:
            for chunk in res.iter_bytes():
                body += chunk
                if len(body) > MAX_PAGE_BYTES:
                    raise FetchError(f"Sayfa beklenenden çok büyük, okunmadı: {url}")
                if time.monotonic() - started > MAX_PAGE_SECONDS:
                    raise httpx.ReadTimeout("Sayfa çok yavaş geldi", request=res.request)
        # Başlıklar ham hâliyle aktarılır: bazı siteler ASCII olmayan karakter gönderiyor (ör. grok.com)
        kept = [(k, v) for k, v in res.headers.raw if k.lower() not in (b"content-encoding", b"content-length", b"transfer-encoding")]
        return httpx.Response(res.status_code, headers=kept, content=bytes(body), request=res.request, history=res.history)

    def _keep_distance(self, host: str) -> None:
        if (last := self._last_request.get(host)) is not None:
            wait = last + (COPY_GAP if host == "web.archive.org" else HOST_GAP) - time.monotonic()
            if wait > 0:
                self._sleep(wait)

    def now(self) -> datetime:
        return self._now()

    def __enter__(self) -> "PageClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _robots_for(self, url: str) -> RobotFileParser | None:
        """None: her şeye izin var. Erişilemeyen robots.txt (5xx/ağ) → sayfa istenmez (RFC 9309).

        Bu geçici bir hatadır (FetchError), kalıcı yasak değil: servis elle kontrole alınmaz.
        """
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self._robots:
            known = self._robots[origin]
            if isinstance(known, FetchError):
                raise known
            return known
        parser = RobotFileParser()
        error: FetchError | None = None
        try:
            res = self._download(f"{origin}/robots.txt", default_headers())
        except httpx.TransportError as exc:
            error = FetchError(f"robots.txt alınamadı, sayfa istenmedi: {exc}")
        else:
            if res.status_code >= 500:
                error = FetchError(f"robots.txt alınamadı (HTTP {res.status_code}), sayfa istenmedi.")
            elif res.status_code >= 400:
                parser = None  # robots.txt yok: kısıt yok
            else:
                parser.parse(res.text.splitlines())
        self._robots[origin] = error or parser
        if error is not None:
            raise error
        return parser

    def allowed(self, url: str) -> bool:
        parser = self._robots_for(url)
        return parser is None or parser.can_fetch(ROBOTS_AGENT, url)

    def get(self, url: str, ready: re.Pattern[str] | None = None) -> Page:
        """ready verilirse sayfa tarayıcıda açılır ve bu kalıp görününce okunur; kurallar aynıdır."""
        if url in self._pages:
            return self._pages[url]
        if not self.allowed(url):
            raise RobotsDisallowedError(f"robots.txt bu sayfaya izin vermiyor: {url}")
        headers = default_headers()
        host = urlsplit(url).netloc
        if host in self._slowed:
            raise RateLimitedError(f"{host} yavaşlamamızı istedi (HTTP 429); bu turda başka sayfası istenmedi.")
        self._keep_distance(host)
        last_error: Exception | None = None
        waited = False
        for attempt in range(MAX_RETRIES + 1):
            if attempt and not waited:
                self._sleep(RETRY_WAITS[attempt - 1])
            try:
                res = self._download(url, headers) if ready is None else self._render(url, headers, ready, self.allowed)
            except httpx.TransportError as exc:
                last_error = exc
                continue
            finally:
                self._last_request[host] = time.monotonic()
            if res.status_code == 429:
                asked = res.headers.get("retry-after", "")
                wait = float(asked) if asked.isdecimal() else SLOW_DOWN_WAIT
                if waited or wait > SLOW_DOWN_LIMIT or attempt == MAX_RETRIES:
                    self._slowed.add(host)
                    raise RateLimitedError(f"{host} yavaşlamamızı istedi (HTTP 429); sonraki kontrolde yeniden denenecek.")
                waited = True
                self._sleep(wait)
                continue
            if res.status_code in (401, 403) or (res.status_code == 503 and looks_like_challenge(res.text)):
                raise BlockedError(f"Site isteği engelledi (HTTP {res.status_code}). Elle kontrol gerekli.")
            if res.status_code >= 500:
                last_error = FetchError(f"Sunucu hatası (HTTP {res.status_code})")
                continue
            if res.status_code != 200:
                raise FetchError(f"Beklenmeyen yanıt (HTTP {res.status_code})")
            if res.headers.get("cf-mitigated") or looks_like_challenge(res.text):
                raise BlockedError("Sayfa bot doğrulaması istiyor. Aşılmaya çalışılmaz, elle kontrol gerekli.")
            self._pages[url] = Page(str(res.url), res.status_code, res.text, self._now())
            return self._pages[url]
        raise FetchError(f"Sayfa alınamadı ({MAX_RETRIES} tekrar sonrası): {last_error}")


# ---------- Arşiv kopyası ----------


def newest_copy(client: PageClient, url: str) -> tuple[Page, datetime]:
    """Resmi sayfanın Internet Archive'daki en yeni kopyası ve çekildiği an. Resmi siteye istek atılmaz."""
    query = urlencode({"url": url, "output": "json", "fl": "timestamp,original", "filter": "statuscode:200",
                       "fastLatest": "true", "limit": -1})
    try:
        rows = json.loads(client.get(f"{CDX_URL}?{query}").text or "[]")
        stamp, original = rows[-1] if len(rows) > 1 else ("", "")
        if not stamp:
            raise CopyUnavailableError("Internet Archive bu sayfanın kopyasını listelemedi.")
        taken = datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
        if client.now() - taken <= COPY_MAX_AGE:
            page = client.get(f"https://web.archive.org/web/{stamp}id_/{original}")
            return replace(page, url=f"https://web.archive.org/web/{stamp}/{original}"), taken
    except CopyUnavailableError:
        raise
    except (FetchError, ValueError, TypeError) as exc:  # arşivin yavaşlatması da geçicidir, ısrar edilmez
        raise CopyUnavailableError(f"Internet Archive şu an yanıt vermedi: {exc}") from exc
    raise FetchError(f"Resmi sayfanın en yeni arşiv kopyası çok eski ({taken:%d.%m.%Y}); elle bakılmalı.")


# ---------- Kanıt kopyası ----------


def save_evidence(service_slug: str, page: Page, base_dir: Path, part: int = 1) -> str:
    """Sayfanın o anki HTML'ini evidence/YYYY-AA-GG/servis-SSDDss.html.gz olarak kaydeder (İstanbul saati).

    Döndürülen yol evidence/ klasörüne görelidir ve ".gz" içermez (price_points.evidence_path, app/evidence.py).
    """
    local = to_istanbul(page.fetched_at)
    suffix = f"-{part}" if part > 1 else ""  # çok sayfalı okuyucunun ek sayfaları
    relative = f"{local:%Y-%m-%d}/{service_slug}-{local:%H%M%S}{suffix}.html"
    header = f"<!-- kaynak: {page.url} | alındı: {page.fetched_at.isoformat()} | HTTP {page.status} -->\n"
    evidence.save(base_dir, relative, header + page.text)
    return relative


# ---------- Doğrulama ----------


class Verdict(StrEnum):
    UNCHANGED = "unchanged"  # yayındaki fiyatla aynı
    CHANGED = "changed"  # farklı, makul aralıkta → onaya düşer
    NEW = "new"  # yayında fiyat yok, ilk kez okundu → onaya düşer
    SUSPICIOUS = "suspicious"  # düşüş veya %60'tan büyük artış
    INVALID = "invalid"  # para birimi/dönem uymuyor, geçersiz tutar, çift kayıt
    MISSING = "missing"  # beklenen paket sayfada bulunamadı
    SKIPPED = "skipped"  # okuyucu bilerek okumadı (ör. kampanya); sebebi raporda, kontrol başarısız sayılmaz


@dataclass
class PlanCheck:
    spec: PlanSpec
    result: FetchResult | None
    previous: Decimal | None
    verdict: Verdict
    reason: str = ""

    @property
    def change_pct(self) -> Decimal | None:
        if self.result is None or not self.previous:
            return None
        return ((self.result.amount - self.previous) / self.previous * 100).quantize(Decimal("0.1"))


@dataclass
class FetchReport:
    fetcher: Fetcher
    checks: list[PlanCheck] = field(default_factory=list)
    evidence_path: str | None = None  # ana sayfanın kanıtı
    evidence_paths: dict[str, str] = field(default_factory=dict)  # sayfa adresi → kanıt
    copy_times: dict[str, datetime] = field(default_factory=dict)  # arşiv kopyasının adresi → çekildiği an
    error: FetchError | None = None

    def evidence_for(self, page_url: str) -> str | None:
        """Fiyatın okunduğu sayfanın kanıtı (bulunamazsa ana sayfanınki)."""
        return self.evidence_paths.get(page_url, self.evidence_path)

    @property
    def ok(self) -> bool:
        return self.error is None and all(c.verdict not in (Verdict.INVALID, Verdict.MISSING) for c in self.checks)


def validate(fetcher: Fetcher, results: list[FetchResult], previous: dict[str, Decimal | None]) -> list[PlanCheck]:
    """Ortak kurallar: para birimi, dönem, pozitif tutar, %60 artış ve düşüş → şüpheli."""
    by_key: dict[str, list[FetchResult]] = {}
    for result in results:
        by_key.setdefault(result.plan_key, []).append(result)

    checks = []
    for spec in fetcher.plans:
        found = by_key.get(spec.key, [])
        prev = previous.get(spec.key)
        if not found:
            skipped = getattr(fetcher, "skip_reasons", {}).get(spec.key)
            if skipped:
                checks.append(PlanCheck(spec, None, prev, Verdict.SKIPPED, skipped))
            else:
                checks.append(PlanCheck(spec, None, prev, Verdict.MISSING, "Paket sayfada bulunamadı."))
            continue
        if len({r.amount for r in found}) > 1:
            checks.append(PlanCheck(spec, found[0], prev, Verdict.INVALID, "Aynı paket için birden fazla farklı fiyat okundu."))
            continue
        result = found[0]
        if result.currency != spec.currency:
            checks.append(PlanCheck(spec, result, prev, Verdict.INVALID, f"Para birimi {result.currency}, beklenen {spec.currency}."))
        elif result.period != spec.period:
            checks.append(PlanCheck(spec, result, prev, Verdict.INVALID, "Dönem uyuşmuyor."))
        elif result.amount <= 0 or result.amount.as_tuple().exponent < -2:
            checks.append(PlanCheck(spec, result, prev, Verdict.INVALID, "Geçersiz tutar."))
        elif prev is None:
            checks.append(PlanCheck(spec, result, prev, Verdict.NEW, "Yayında fiyat yok."))
        elif result.amount == prev:
            checks.append(PlanCheck(spec, result, prev, Verdict.UNCHANGED))
        elif result.amount < prev:
            checks.append(PlanCheck(spec, result, prev, Verdict.SUSPICIOUS, "Fiyat düşmüş görünüyor."))
        elif result.amount > prev * (1 + SUSPICIOUS_INCREASE):
            checks.append(PlanCheck(spec, result, prev, Verdict.SUSPICIOUS, "%60'tan büyük artış."))
        else:
            checks.append(PlanCheck(spec, result, prev, Verdict.CHANGED))

    unknown = set(by_key) - {p.key for p in fetcher.plans}
    if unknown:
        raise ParseError(f"Okuyucu tanımsız paket döndürdü: {sorted(unknown)}")
    return checks


def _read(fetcher: Fetcher, pages: list[tuple[str, str]], open_page: Callable[[str], tuple[str, str]] | None) -> list[FetchResult]:
    """Sayfaları okur; eksik paket kalırsa ve okuyucunun ikinci resmi sayfası varsa ona da bir kez bakar."""
    failure: ParseError | None = None
    try:
        results = fetcher.parse_pages(pages)
    except ParseError as exc:
        if any(spec.channel != Channel.APP_STORE for spec in fetcher.plans):
            raise
        results, failure = [], exc
    found = {r.plan_key for r in results}
    missing = [spec for spec in fetcher.plans if spec.key not in found]
    view = fetcher.other_view(missing) if missing and open_page else None
    if view:
        try:
            strict = failure is not None and not isinstance(failure, NotListedError)
            results = results + fetcher.parse_other_view([*pages, open_page(view)], {spec.key for spec in missing}, strict)
        except FetchError as exc:  # ikinci sayfa olmasa da ilk sayfadan okunanlar geçerlidir
            fetcher.page_error(view, exc)
    if failure is not None and not results:
        raise failure
    return results


def run_fetcher(
    fetcher: Fetcher,
    client: PageClient,
    previous: dict[str, Decimal | None],
    evidence_dir: Path | None = None,
    html: str | None = None,
    skip_urls: frozenset[str] = frozenset(),
) -> FetchReport:
    """Sayfayı alır (veya verilen HTML'i kullanır), kanıtı kaydeder, okur ve doğrular. Hata fırlatmaz.

    skip_urls: daha önce bizi engellediği için istenmeyecek isteğe bağlı ek sayfalar.
    """
    report = FetchReport(fetcher)
    try:
        if html is not None:
            if fetcher.extra_urls or (fetcher.urls and fetcher.archived_pages):
                raise FetchError("Yerel dosyayla deneme sadece tek sayfalı okuyucularda yapılabilir.")
            pages = [(fetcher.url, html)]
        else:
            pages = []
            for part, requested in enumerate(fetcher.urls, start=1):
                if requested in skip_urls and requested in fetcher.optional_pages:
                    for key in fetcher.optional_pages[requested]:
                        fetcher.skip(key, "Bu paketin sayfası daha önce engellediği için istenmedi; elle kontrol gerekli.")
                    pages.append((requested, ""))
                    continue
                try:
                    page = client.get(requested, fetcher.rendered.get(requested))
                except FetchError as exc:
                    if requested not in fetcher.optional_pages:
                        raise
                    fetcher.page_error(requested, exc)
                    if isinstance(exc, RateLimitedError):
                        for key in fetcher.optional_pages[requested]:
                            fetcher.skip(key, "Site yavaşlamamızı istedi; sonraki kontrolde okunacak.")
                    pages.append((requested, ""))
                    continue
                page = replace(page, text=fetcher.trim_page(requested, page.text))
                path = save_evidence(fetcher.service_slug, page, evidence_dir or EVIDENCE_DIR, part=part)
                report.evidence_paths[page.url] = report.evidence_paths[requested] = path
                report.evidence_path = report.evidence_path or path
                pages.append((page.url, page.text))
            if pages and (linked := fetcher.linked_url(pages[0][1])):
                page = client.get(linked)
                page = replace(page, text=fetcher.trim_linked(page.text))
                path = save_evidence(fetcher.service_slug, page, evidence_dir or EVIDENCE_DIR, part=len(pages) + 1)
                report.evidence_paths[fetcher.url] = path  # fiyat bu dosyada yazar
                pages.append((page.url, page.text))
            for requested in fetcher.archived_pages:
                page, taken = newest_copy(client, requested)
                path = save_evidence(fetcher.service_slug, page, evidence_dir or EVIDENCE_DIR, part=len(pages) + 1)
                report.evidence_paths[page.url] = path
                report.evidence_path = report.evidence_path or path
                report.copy_times[page.url] = taken
                pages.append((page.url, page.text))

        def open_page(requested: str) -> tuple[str, str]:
            page = client.get(requested)
            path = save_evidence(fetcher.service_slug, page, evidence_dir or EVIDENCE_DIR, part=len(pages) + 1)
            report.evidence_paths[page.url] = path
            return page.url, page.text

        report.checks = validate(fetcher, _read(fetcher, pages, open_page if html is None else None), previous)
    except FetchError as exc:
        report.error = exc
    return report
