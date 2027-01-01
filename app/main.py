"""FastAPI uygulaması."""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, PlainTextResponse
from slowapi.errors import RateLimitExceeded
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import BASE_DIR, get_settings
from app.db import get_db
from app.responses import UTF8JSONResponse
from app.ratelimit import limiter
from app.routers import admin, admin_tools, alerts, api, public, reports
from app.services import auth
from app.shield import PageCacheMiddleware, QuietFlood, RateLimitMiddleware, VisitorAddressMiddleware
from app.static_files import StaticAssets
from app.templating import templates
from app.watchdog import watch

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    stopped = watch(asyncio.get_running_loop())  # site donarsa süreç kendini yeniden başlatır
    yield
    stopped.set()


app = FastAPI(
    title=settings.site_name,
    lifespan=lifespan,
    default_response_class=UTF8JSONResponse,
    # Otomatik API dokümantasyon sayfaları herkese açık olmasın
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.mount("/static", StaticAssets(directory=BASE_DIR / "app" / "static"), name="static")
app.state.limiter = limiter
logging.getLogger("uvicorn.access").addFilter(alerts.HideAlertTokens())
for name in ("uvicorn.access", "uvicorn.error"):
    logging.getLogger(name).addFilter(QuietFlood())
app.add_exception_handler(admin.LoginRequired, admin.login_required_handler)
app.add_exception_handler(admin.CsrfFailed, admin.csrf_failed_handler)


@app.exception_handler(auth.TooBusy)
@app.exception_handler(RateLimitExceeded)
async def too_many_requests(request: Request, exc: Exception):
    if not request.url.path.startswith("/yonetim"):
        return templates.TemplateResponse(
            request, "error_page.html",
            {"title": "Çok fazla deneme", "text": "Kısa sürede çok fazla istek geldi. Biraz bekleyip tekrar deneyin."},
            status_code=429,
        )
    return templates.TemplateResponse(
        request, "admin/error.html",
        {"error": "Çok fazla deneme yaptınız. Bir dakika bekleyip tekrar deneyin.", "errors": {}, "message": None},
        status_code=429,
    )


# Bütün betik, stil ve yazı tipleri kendi dosyalarımız; satır içi betik/stil ve dış kaynak yok
CONTENT_SECURITY_POLICY = "; ".join((
    "default-src 'none'", "script-src 'self'", "style-src 'self'", "img-src 'self' data:", "font-src 'self'",
    "connect-src 'self'", "form-action 'self'", "base-uri 'none'", "frame-ancestors 'none'",
))


MAX_FORM_BYTES = 64 * 1024  # /bildir dosya aldığı için kendi sınırını (5 MB) kendisi uygular


def _too_large(request: Request) -> PlainTextResponse | None:
    """Formlara çok büyük veri gönderilirse okunmadan reddedilir."""
    if request.method in ("GET", "HEAD", "OPTIONS") or request.url.path == "/bildir":
        return None
    length = request.headers.get("content-length", "0")
    if "transfer-encoding" in request.headers or not length.isdecimal() or int(length) > MAX_FORM_BYTES:
        return PlainTextResponse("Gönderilen veri çok büyük.", status_code=413)
    return None


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Her sayfaya güvenlik başlıkları. Admin sayfaları ayrıca önbelleğe alınmaz, arama motorlarında görünmez."""
    response = _too_large(request) or await call_next(request)
    response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)  # kanıt dosyası daha sıkısını koyar
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    # Başka siteler sayfalarımızı pencere üzerinden yönetemez, dosyalarımızı kendi sayfasına gömemez
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if settings.site_url.startswith("https://"):
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=()"
    if request.url.path.startswith("/yonetim"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        # same-origin: kendi formlarımızda tarayıcı Origin/Referer gönderir (CSRF kontrolü bunu ister),
        # dış sitelere adres gitmez. no-referrer olursa Safari form POST'unda "Origin: null" gönderir
        # ve giriş "Güvenlik doğrulaması başarısız" hatasıyla reddedilir.
        response.headers["Referrer-Policy"] = "same-origin"
    elif request.url.path in ("/alarm", "/bildir", "/bize-ulasin", "/eksik-abonelik") or request.url.path.startswith("/alarm/"):
        # Adreste gizli link anahtarı olabilir: önbelleğe alınmaz, dış siteye gönderilmez (form için same-origin)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "same-origin"
    return response


# Son eklenen en dışta çalışır: ziyaretçinin adresi, Host kontrolü, istek sınırı, sonra sayfa hafızası.
# Host kontrolü, başka bir sitenin kendi adını bu bilgisayara yönlendirip sayfaları okumasını önler (DNS rebinding).
app.add_middleware(PageCacheMiddleware, seconds=settings.page_cache_seconds)
app.add_middleware(RateLimitMiddleware, per_minute=settings.page_rate_limit)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list, www_redirect=False)
app.add_middleware(VisitorAddressMiddleware, header=settings.client_ip_header)


_ERROR_PAGE = (
    '<!doctype html><html lang="tr"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
    "<title>Kısa bir sorun var</title><h1>Kısa bir sorun var</h1>"
    "<p>Sayfa şu anda açılamadı. Birkaç dakika sonra yeniden deneyin.</p><p><a href=\"/\">Ana sayfa</a></p></html>"
)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception) -> HTMLResponse:
    """Beklenmeyen hata: ayrıntı sadece günlük dosyasına yazılır. Veritabanı gerektirmeyen, sabit bir sayfadır."""
    return HTMLResponse(_ERROR_PAGE, status_code=500, headers={
        "Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
    })


@app.exception_handler(StarletteHTTPException)
async def not_found_page(request: Request, exc: StarletteHTTPException):
    """404'te Türkçe sayfa; hata ayrıntısı gösterilmez. Diğer hatalar varsayılan yanıtla döner."""
    if exc.status_code == 404 and not request.url.path.startswith(("/api/", "/static/")):
        return templates.TemplateResponse(request, "404.html", {}, status_code=404)
    return await http_exception_handler(request, exc)


@app.get("/saglik")
def health(db: Session = Depends(get_db)) -> UTF8JSONResponse:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return UTF8JSONResponse({"durum": "hata", "veritabani": "bağlanılamadı"}, status_code=503)
    return UTF8JSONResponse({"durum": "ok", "veritabani": "bağlı"})


app.include_router(api.router)
app.include_router(admin.router)
app.include_router(admin_tools.router)
app.include_router(reports.router)
app.include_router(alerts.router)

# Herkese açık sayfalar en sonda: Adım 4'teki /{servis-slug} diğer adresleri gölgelemesin
app.include_router(public.router)
