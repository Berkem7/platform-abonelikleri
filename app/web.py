"""Formlar için ortak güvenlik yardımcıları: cookie ayarları ve istek kaynağı kontrolü."""

import re
import secrets
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import Response

from app.config import get_settings
from app.services.auth import csrf_matches


def cookie_name(name: str) -> str:
    # __Host- öneki: sadece Secure, alan adı yok, yol "/" — tarayıcı alt alan adlarından ezilmesine izin vermez
    return f"__Host-{name}" if get_settings().session_cookie_secure else name


def set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    response.set_cookie(
        name, value, max_age=max_age, path="/", httponly=True,
        secure=get_settings().session_cookie_secure, samesite="lax",
    )


def delete_cookie(response: Response, name: str) -> None:
    response.delete_cookie(name, path="/", secure=get_settings().session_cookie_secure, httponly=True, samesite="lax")


_CSRF = re.compile(r"[A-Za-z0-9_-]{20,100}")


def form_token(request: Request) -> str:
    """Girişsiz formların CSRF anahtarı. Birden fazla sekme açık olabilir: var olan anahtar korunur."""
    current = request.cookies.get(cookie_name("form"), "")
    return current if _CSRF.fullmatch(current) else secrets.token_urlsafe(32)


def set_form_token(response: Response, token: str) -> None:
    set_cookie(response, cookie_name("form"), token, max_age=3600)


def form_token_ok(request: Request, submitted) -> bool:
    return same_origin(request) and csrf_matches(request.cookies.get(cookie_name("form")), str(submitted or ""))


def same_origin(request: Request) -> bool:
    """Origin (yoksa Referer) varsa isteğin kendi adresiyle aynı olmalı.

    "Origin: null" (sandbox'lı çerçeve, gizlenmiş kaynak) reddedilir. Formlu sayfalar bu yüzden
    Referrer-Policy: same-origin gönderir; no-referrer olsaydı tarayıcı kendi formumuzda da null gönderirdi.
    """
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source:
        return True  # bazı tarayıcılar göndermez; CSRF anahtarı yine zorunlu
    parsed = urlsplit(source)
    return (parsed.scheme, parsed.netloc) == (request.url.scheme, request.url.netloc)
