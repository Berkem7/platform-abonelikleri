"""Admin paneli: güvenli giriş (argon2 + TOTP), oturum, CSRF, kilit, rate limit ve onay akışı."""

import re
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pyotp
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import evidence
from app.config import BASE_DIR, Settings, get_settings
from app.db import get_db
from app.main import app
from app.models import AdminSession, AdminUser, Plan, PricePoint, Service
from app.models.enums import Currency, PriceStatus, SourceType
from app.ratelimit import limiter
from app.schemas.admin import parse_amount
from app.services import auth
from app.timeutil import today_istanbul
from scripts import create_admin
from tests.seeding import seed_with_dates

EMAIL = "admin@ornek.com"
PASSWORD = "cok-gizli-sifre-123"
T0 = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self, value: datetime):
        self.value = value

    def advance(self, **kw) -> None:
        self.value += timedelta(**kw)


@pytest.fixture(autouse=True)
def totp_key(monkeypatch):
    monkeypatch.setattr(get_settings(), "totp_encryption_key", SecretStr(Fernet.generate_key().decode()))


@pytest.fixture(autouse=True)
def fresh_limiter():
    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture
def clock(monkeypatch) -> Clock:
    c = Clock(T0)
    monkeypatch.setattr(auth, "now", lambda: c.value)
    return c


@pytest.fixture
def client(db: Session, monkeypatch) -> Iterator[TestClient]:
    # Yerel .env'de SESSION_COOKIE_SECURE=false olabilir (Safari); testler yayındaki gibi Secure çalışır
    monkeypatch.setattr(get_settings(), "session_cookie_secure", True)
    app.dependency_overrides[get_db] = lambda: db
    # Secure cookie'ler sadece https üzerinden geri gönderilir
    with TestClient(app, base_url="https://testserver") as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def admin(db: Session) -> tuple[AdminUser, str]:
    user, secret = create_admin.setup_admin(db, EMAIL, PASSWORD, reset=False)
    db.flush()
    return user, secret


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def code_at(secret: str, when: datetime, steps: int = 0) -> str:
    return pyotp.TOTP(secret).at(when + timedelta(seconds=30 * steps))


def post_login(client: TestClient, email: str = EMAIL, password: str = PASSWORD, **kw):
    csrf = csrf_of(client.get("/yonetim/giris").text)
    return client.post("/yonetim/giris", data={"email": email, "password": password, "csrf_token": csrf},
                       follow_redirects=False, **kw)


def post_code(client: TestClient, code: str):
    csrf = csrf_of(client.get("/yonetim/dogrulama").text)
    return client.post("/yonetim/dogrulama", data={"code": code, "csrf_token": csrf}, follow_redirects=False)


def login(client: TestClient, secret: str, clock: Clock) -> str:
    """Tam giriş yapar, sonraki formlar için CSRF anahtarını döner."""
    assert post_login(client).status_code == 303
    res = post_code(client, code_at(secret, clock.value))
    assert res.status_code == 303 and res.headers["location"] == "/yonetim"
    return csrf_of(client.get("/yonetim").text)


def set_cookies(res) -> list[str]:
    return res.headers.get_list("set-cookie")


# ---------- Birim: şifre, şifreleme, TOTP, tutar ----------


def test_password_hashing():
    hashed = auth.hash_password(PASSWORD)
    assert hashed.startswith("$argon2") and PASSWORD not in hashed
    assert auth.verify_password(hashed, PASSWORD)
    assert not auth.verify_password(hashed, PASSWORD + "x")
    assert not auth.verify_password(None, PASSWORD)
    assert not auth.verify_password("bozuk-hash", PASSWORD)
    with pytest.raises(ValueError):
        auth.hash_password("kisa")


def test_totp_secret_is_encrypted(monkeypatch):
    token = auth.encrypt_secret("JBSWY3DPEHPK3PXP")
    assert "JBSWY3DPEHPK3PXP" not in token
    assert auth.decrypt_secret(token) == "JBSWY3DPEHPK3PXP"
    monkeypatch.setattr(get_settings(), "totp_encryption_key", SecretStr(Fernet.generate_key().decode()))
    with pytest.raises(auth.ConfigurationError):
        auth.decrypt_secret(token)  # anahtar değişti
    monkeypatch.setattr(get_settings(), "totp_encryption_key", SecretStr(""))
    with pytest.raises(auth.ConfigurationError, match="TOTP_ENCRYPTION_KEY"):
        auth.encrypt_secret("x")


def test_verify_totp_window_and_replay(db: Session, admin):
    user, secret = admin
    assert not auth.verify_totp(user, code_at(secret, T0, steps=2), T0)  # 60 sn ileri: kabul edilmez
    assert not auth.verify_totp(user, "12345", T0)
    assert not auth.verify_totp(user, "abcdef", T0)
    assert auth.verify_totp(user, code_at(secret, T0, steps=-1), T0)  # 30 sn saat kayması
    assert auth.verify_totp(user, code_at(secret, T0), T0)
    assert not auth.verify_totp(user, code_at(secret, T0), T0)  # aynı kod ikinci kez
    assert not auth.verify_totp(user, code_at(secret, T0, steps=-1), T0)  # eski adım


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1299.99", "1299.99"), ("1299,99", "1299.99"), ("1.299,99", "1299.99"), ("1.299,99 ₺", "1299.99"),
     ("49", "49.00"), ("0,5", "0.50")],
)
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["", "0", "-5", "abc", "1.299.99", "1,999", "12,345", "1e3", "NaN", "999999999"])
def test_parse_amount_rejects(raw):
    # "1,999" → 1.999 (3 ondalık) reddedilir; binlik ayırıcıyı virgülle yazmak belirsiz
    with pytest.raises(ValueError):
        parse_amount(raw)


def test_insecure_cookie_only_allowed_in_development():
    Settings(app_env="development", session_cookie_secure=False)
    with pytest.raises(ValidationError):
        Settings(app_env="production", session_cookie_secure=False)


# ---------- Giriş akışı ----------


def test_successful_login_sets_secure_session_cookie(client, admin, clock):
    res = post_login(client)
    assert res.status_code == 303 and res.headers["location"] == "/yonetim/dogrulama"
    pending_cookie = next(c for c in set_cookies(res) if c.startswith("__Host-yonetim="))
    assert "Max-Age=300" in pending_cookie

    res = post_code(client, code_at(admin[1], clock.value))
    assert res.status_code == 303
    cookie = next(c for c in set_cookies(res) if c.startswith("__Host-yonetim="))
    for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=28800"):
        assert flag.lower() in cookie.lower(), flag
    assert "Onay bekleyenler" in client.get("/yonetim").text


def test_session_token_changes_after_totp(client, db, admin, clock):
    post_login(client)
    pending_token = client.cookies.get("__Host-yonetim")
    post_code(client, code_at(admin[1], clock.value))
    active_token = client.cookies.get("__Host-yonetim")
    assert active_token and active_token != pending_token
    # Veritabanında sadece özet var, ham anahtar yok
    hashes = list(db.scalars(select(AdminSession.token_hash)))
    assert active_token not in hashes and len(hashes) == 1


@pytest.mark.parametrize(("email", "password"), [(EMAIL, "yanlis-sifre-123"), ("yok@ornek.com", PASSWORD)])
def test_wrong_credentials_give_generic_error(client, admin, clock, email, password):
    res = post_login(client, email=email, password=password)
    assert res.status_code == 400
    assert "E-posta, şifre veya kod hatalı" in res.text
    assert "__Host-yonetim=" not in " ".join(set_cookies(res))


def test_wrong_totp_code(client, admin, clock):
    post_login(client)
    res = post_code(client, "000000")
    assert res.status_code == 400 and "E-posta, şifre veya kod hatalı" in res.text
    assert client.get("/yonetim", follow_redirects=False).status_code == 303


def test_lockout_after_five_failures(client, db, admin, clock, monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)  # sadece kilidi test et
    for _ in range(5):
        assert post_login(client, password="yanlis-sifre-123").status_code == 400
    user = admin[0]
    db.refresh(user)
    assert user.locked_until == T0 + auth.LOCK_DURATION

    assert post_login(client).status_code == 400  # doğru şifre de kilitliyken reddedilir
    clock.advance(minutes=15, seconds=1)
    assert post_login(client).status_code == 303


def test_simultaneous_wrong_logins_are_counted_one_by_one(engine):
    """Aynı anda gelen denemeler sayacı aynı değerden okursa 5 deneme sınırı hiç dolmazdı."""
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as s:
        user = AdminUser(email="yaris@ornek.com", password_hash="x")
        s.add(user)
        s.commit()
    ready = threading.Barrier(auth.MAX_FAILED_ATTEMPTS)

    def attempt():
        with factory() as s:
            row = s.scalars(select(AdminUser).where(AdminUser.email == "yaris@ornek.com")).one()
            ready.wait(5)  # hepsi sayacı "0" okudu
            auth.lock_row(s, row)
            auth.register_failure(s, row, T0)
            s.commit()

    try:
        threads = [threading.Thread(target=attempt) for _ in range(auth.MAX_FAILED_ATTEMPTS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        with factory() as s:
            assert auth.is_locked(s.get(AdminUser, user.id), T0)
    finally:
        with factory() as s:
            s.delete(s.get(AdminUser, user.id))
            s.commit()


def test_wrong_guesses_do_not_log_the_real_admin_out(client, db, admin, clock, monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    login(client, admin[1], clock)
    with TestClient(app, base_url="https://testserver") as stranger:
        for _ in range(5):
            post_login(stranger, password="yanlis-sifre-123")
    db.refresh(admin[0])
    assert auth.is_locked(admin[0], clock.value)  # yeni giriş kilitli
    assert client.get("/yonetim").status_code == 200  # açık oturum sürüyor


def test_too_many_password_checks_at_once_are_refused(client, admin, clock):
    """Her hesap 64 MB bellek ister: yağmurda sunucunun belleği dolmaz, giriş "biraz bekleyin" der."""
    for _ in range(3):
        assert auth._hash_slots.acquire(blocking=False)
    try:
        res = post_login(client)
    finally:
        for _ in range(3):
            auth._hash_slots.release()
    assert res.status_code == 429 and "Çok fazla deneme" in res.text
    assert post_login(client).status_code == 303


def test_admin_forms_never_run_on_the_event_loop():
    """"async def" uçta veritabanı beklenirse bütün site bekler."""
    import inspect

    from app.routers import admin as panel, admin_tools

    for router in (panel.router, admin_tools.router):
        for route in router.routes:
            assert not inspect.iscoroutinefunction(inspect.unwrap(route.endpoint)), route.path


def test_totp_failures_count_towards_lockout(client, db, admin, clock, monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    post_login(client)
    for _ in range(4):
        assert post_code(client, "000000").status_code == 400
    res = post_code(client, "111111")  # 5. hata: kilit, oturum kapanır
    assert res.status_code == 303 and res.headers["location"] == "/yonetim/giris"
    assert db.scalars(select(AdminSession)).all() == []
    assert post_login(client).status_code == 400


def test_rate_limit_on_login(client, admin, clock):
    for _ in range(5):
        post_login(client, password="yanlis-sifre-123")
    res = post_login(client, password="yanlis-sifre-123")
    assert res.status_code == 429
    assert "Çok fazla deneme" in res.text


def test_login_requires_csrf_and_same_origin(client, admin, clock):
    client.get("/yonetim/giris")
    res = client.post("/yonetim/giris", data={"email": EMAIL, "password": PASSWORD, "csrf_token": "yanlis"},
                      follow_redirects=False)
    assert res.status_code == 403
    res = post_login(client, headers={"origin": "https://kotu-site.example"})
    assert res.status_code == 403


def browser_post_headers(page, form_url: str) -> dict[str, str]:
    """Tarayıcının bu sayfadaki formu gönderirken ekleyeceği Origin/Referer (Fetch standardı).

    Sayfa Referrer-Policy: no-referrer derse Safari (ve standart) Origin'i "null" yapar, Referer göndermez.
    """
    url = httpx.URL(str(page.url))
    origin = f"{url.scheme}://{url.netloc.decode()}"
    policy = page.headers.get("referrer-policy", "strict-origin-when-cross-origin")
    if policy == "no-referrer":
        return {"origin": "null"}
    return {"origin": origin, "referer": str(url)}


@pytest.mark.parametrize("base_url, secure", [
    ("https://testserver", True),
    ("http://localhost:8000", False),  # yerelde Safari: SESSION_COOKIE_SECURE=false
])
def test_browser_login_flow_with_origin_headers(db, admin, clock, monkeypatch, base_url, secure):
    """Safari'deki "Güvenlik doğrulaması başarısız" hatasının testi: tarayıcı gibi Origin/Referer gönderilir."""
    monkeypatch.setattr(get_settings(), "session_cookie_secure", secure)
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app, base_url=base_url) as browser:
            page = browser.get("/yonetim/giris")
            assert page.headers["referrer-policy"] == "same-origin"
            res = browser.post("/yonetim/giris", follow_redirects=False,
                               headers=browser_post_headers(page, "/yonetim/giris"),
                               data={"email": EMAIL, "password": PASSWORD, "csrf_token": csrf_of(page.text)})
            assert res.status_code == 303 and res.headers["location"] == "/yonetim/dogrulama"

            page = browser.get("/yonetim/dogrulama")
            res = browser.post("/yonetim/dogrulama", follow_redirects=False,
                               headers=browser_post_headers(page, "/yonetim/dogrulama"),
                               data={"code": code_at(admin[1], clock.value), "csrf_token": csrf_of(page.text)})
            assert res.status_code == 303 and res.headers["location"] == "/yonetim"
            assert browser.get("/yonetim", follow_redirects=False).status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_null_origin_is_rejected(client, admin, clock):
    assert post_login(client, headers={"origin": "null"}).status_code == 403


def test_pages_require_login(client):
    for path in ("/yonetim", "/yonetim/fiyat-gir", "/yonetim/servisler", "/yonetim/kategoriler", "/yonetim/onay/1"):
        res = client.get(path, follow_redirects=False)
        assert res.status_code == 303 and res.headers["location"] == "/yonetim/giris", path
    res = client.get("/yonetim/dogrulama", follow_redirects=False)
    assert res.headers["location"] == "/yonetim/giris"


def test_password_step_alone_does_not_grant_access(client, admin, clock):
    post_login(client)
    assert client.get("/yonetim", follow_redirects=False).status_code == 303


def test_pending_step_expires_after_5_minutes(client, admin, clock):
    post_login(client)
    clock.advance(minutes=5, seconds=1)
    res = client.get("/yonetim/dogrulama", follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/yonetim/giris"


def test_session_expires_after_8_hours(client, admin, clock):
    login(client, admin[1], clock)
    clock.advance(hours=7, minutes=59)
    assert client.get("/yonetim", follow_redirects=False).status_code == 200
    clock.advance(minutes=2)
    assert client.get("/yonetim", follow_redirects=False).status_code == 303


def test_logout_invalidates_session(client, db, admin, clock):
    csrf = login(client, admin[1], clock)
    token = client.cookies.get("__Host-yonetim")
    res = client.post("/yonetim/cikis", data={"csrf_token": csrf}, follow_redirects=False)
    assert res.status_code == 303
    client.cookies.set("__Host-yonetim", token)  # eski anahtarla tekrar denense bile
    assert client.get("/yonetim", follow_redirects=False).status_code == 303


def test_logout_requires_csrf(client, admin, clock):
    login(client, admin[1], clock)
    assert client.post("/yonetim/cikis", data={}, follow_redirects=False).status_code == 403
    assert client.get("/yonetim", follow_redirects=False).status_code == 200


@pytest.mark.parametrize("path", ["/", "/netflix", "/olmayan-sayfa", "/yonetim/giris", "/static/js/theme.js", "/saglik"])
def test_security_headers_on_every_page(client, path):
    headers = client.get(path).headers
    csp = headers["content-security-policy"]
    assert "default-src 'none'" in csp and "script-src 'self';" in csp and "unsafe" not in csp and "http" not in csp
    assert headers["x-content-type-options"] == "nosniff" and headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] in ("same-origin", "strict-origin-when-cross-origin")


def test_templates_have_no_inline_script_or_style():
    # Satır içi betik/stil CSP yüzünden çalışmaz; sadece veri taşıyan application/json serbest
    for path in (BASE_DIR / "app" / "templates").rglob("*.html"):
        html = path.read_text(encoding="utf-8")
        assert not re.search(r"<style|\sstyle=|\son(?:click|change|submit|load|input)=|javascript:", html), path
        assert not re.search(r"<script(?![^>]*(?:src=|application/json))", html), path


def test_admin_security_headers(client):
    res = client.get("/yonetim/giris")
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["x-frame-options"] == "DENY"
    assert "noindex" in res.headers["x-robots-tag"]
    assert '<meta name="robots" content="noindex, nofollow">' in res.text


# ---------- Onay akışı ----------


@pytest.fixture
def seeded(db: Session) -> Session:
    seed_with_dates(db)
    db.flush()
    return db


def pending_point(db: Session, service_slug: str, plan_name: str) -> PricePoint:
    return db.scalars(
        select(PricePoint).join(Plan).join(Service).where(
            Service.slug == service_slug, Plan.name == plan_name, PricePoint.status == PriceStatus.PENDING
        )
    ).first()


def test_pending_list_shows_seed_prices(client, seeded, admin, clock):
    login(client, admin[1], clock)
    html = client.get("/yonetim").text
    assert "Netflix" in html and "259,99 ₺" in html
    assert "Kaynak yok" in html
    assert '<span class="count-pill">43</span>' in html


def test_approve_requires_source_when_missing(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "netflix", "Temel")
    res = client.post(f"/yonetim/onay/{point.id}/onayla",
                      data={"csrf_token": csrf, "effective_from": today_istanbul().isoformat()})
    assert res.status_code == 400
    assert "resmi kaynak linkini girin" in res.text
    seeded.refresh(point)
    assert point.status == PriceStatus.PENDING


def test_approve_publishes_price(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "netflix", "Temel")
    assert "259,99" not in client.get("/netflix").text

    res = client.post(f"/yonetim/onay/{point.id}/onayla", data={
        "csrf_token": csrf, "source_url": "https://help.netflix.com/tr/node/24926",
        "source_type": "official_page", "effective_from": today_istanbul().isoformat(),
    }, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/yonetim?mesaj=onaylandi"

    seeded.refresh(point)
    assert point.status == PriceStatus.APPROVED
    assert point.amount == Decimal("259.99")  # tutar değişmedi
    assert point.approved_by == EMAIL and point.approved_at == T0
    assert point.source_url == "https://help.netflix.com/tr/node/24926"
    assert "259,99 ₺" in client.get("/netflix").text


def test_approve_rejects_http_source(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "netflix", "Temel")
    res = client.post(f"/yonetim/onay/{point.id}/onayla", data={
        "csrf_token": csrf, "source_url": "http://help.netflix.com/tr", "effective_from": "2026-12-05",
    })
    assert res.status_code == 400 and "https:// ile başlayan" in res.text


def test_reject(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "spotify", "Bireysel")
    client.post(f"/yonetim/onay/{point.id}/reddet", data={"csrf_token": csrf, "reason": "Resmi sayfada farklı"})
    seeded.refresh(point)
    assert point.status == PriceStatus.REJECTED
    assert f"Reddedildi: {EMAIL}" in point.note and "Resmi sayfada farklı" in point.note
    assert "115,00" not in client.get("/spotify").text


def test_correct_adds_new_row_and_never_overwrites(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "spotify", "Bireysel")
    res = client.post(f"/yonetim/onay/{point.id}/duzelt", data={
        "csrf_token": csrf, "amount": "119,99", "effective_from": today_istanbul().isoformat(),
        "source_url": "https://www.spotify.com/tr/premium/", "source_type": "official_page",
    }, follow_redirects=False)
    assert res.headers["location"] == "/yonetim?mesaj=duzeltildi"

    seeded.refresh(point)
    assert point.status == PriceStatus.REJECTED and point.amount == Decimal("115.00")
    new = seeded.scalars(select(PricePoint).where(PricePoint.plan_id == point.plan_id,
                                                  PricePoint.status == PriceStatus.APPROVED)).one()
    assert new.amount == Decimal("119.99") and new.id != point.id
    assert f"#{point.id}" in new.note and f"#{new.id}" in point.note
    assert "119,99 ₺" in client.get("/spotify").text


def test_cannot_review_twice(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    point = pending_point(seeded, "spotify", "Duo")
    client.post(f"/yonetim/onay/{point.id}/reddet", data={"csrf_token": csrf})
    res = client.post(f"/yonetim/onay/{point.id}/reddet", data={"csrf_token": csrf})
    assert res.status_code == 400 and "onay beklemiyor" in res.text


def test_review_requires_csrf(client, seeded, admin, clock):
    login(client, admin[1], clock)
    point = pending_point(seeded, "spotify", "Aile")
    assert client.post(f"/yonetim/onay/{point.id}/reddet", data={}).status_code == 403
    seeded.refresh(point)
    assert point.status == PriceStatus.PENDING


# ---------- Elle fiyat girişi ----------


def test_manual_price_entry(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    plan = seeded.scalars(select(Plan).join(Service).where(Service.slug == "exxen", Plan.name == "Reklamlı")).one()
    data = {"csrf_token": csrf, "plan_id": str(plan.id), "amount": "1.299,99",
            "effective_from": today_istanbul().isoformat(), "source_url": "https://www.exxen.com/tr",
            "source_type": "official_page"}
    res = client.post("/yonetim/fiyat-gir", data=data, follow_redirects=False)
    assert res.headers["location"] == "/yonetim/fiyat-gir?mesaj=fiyat-eklendi"
    point = seeded.scalars(select(PricePoint).where(PricePoint.plan_id == plan.id)).one()
    assert point.status == PriceStatus.APPROVED and point.amount == Decimal("1299.99")
    assert point.currency == Currency.TRY and point.source_type == SourceType.OFFICIAL_PAGE
    assert "1.299,99 ₺" in client.get("/exxen").text

    dup = client.post("/yonetim/fiyat-gir", data=data)
    assert dup.status_code == 400 and "zaten var" in dup.text


@pytest.mark.parametrize(
    ("changes", "message"),
    [({"source_url": ""}, "Bu alan zorunlu"), ({"source_url": "http://x.com"}, "https:// ile başlayan"),
     ({"amount": "0"}, "sıfırdan büyük"), ({"amount": "abc"}, "sayı olmalı"),
     ({"effective_from": "dün"}, "Geçerli bir tarih")],
)
def test_manual_price_validation(client, seeded, admin, clock, changes, message):
    csrf = login(client, admin[1], clock)
    plan = seeded.scalars(select(Plan)).first()
    data = {"csrf_token": csrf, "plan_id": str(plan.id), "amount": "10", "effective_from": "2026-12-01",
            "source_url": "https://ornek.com"} | changes
    res = client.post("/yonetim/fiyat-gir", data=data)
    assert res.status_code == 400 and message in res.text


# ---------- Katalog yönetimi ----------


def test_create_and_edit_service(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    category = seeded.scalars(select(Service).where(Service.slug == "netflix")).one().category
    data = {"csrf_token": csrf, "name": "Yeni Dizi", "slug": "yeni-dizi", "initials": "YD",
            "category_id": str(category.id), "is_active": "on", "check_mode": "manual"}
    res = client.post("/yonetim/servisler/yeni", data=data, follow_redirects=False)
    assert res.status_code == 303
    service = seeded.scalars(select(Service).where(Service.slug == "yeni-dizi")).one()
    assert service.check_mode.value == "manual" and service.is_active
    assert client.get("/yeni-dizi").status_code == 200

    data |= {"is_active": ""}  # pasif yap
    client.post(f"/yonetim/servisler/{service.id}", data={k: v for k, v in data.items() if v})
    seeded.refresh(service)
    assert not service.is_active
    assert client.get("/yeni-dizi").status_code == 404


@pytest.mark.parametrize(
    ("slug", "message"),
    [("zamlar", "ayrılmış"), ("netflix", "başka bir serviste"), ("Büyük Harf", "Sadece küçük harf")],
)
def test_service_slug_validation(client, seeded, admin, clock, slug, message):
    csrf = login(client, admin[1], clock)
    category_id = seeded.scalars(select(Service)).first().category_id
    res = client.post("/yonetim/servisler/yeni", data={
        "csrf_token": csrf, "name": "X", "slug": slug, "initials": "X", "category_id": str(category_id),
    })
    assert res.status_code == 400 and message in res.text


def test_plan_create_duplicate_and_locked_currency(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    service = seeded.scalars(select(Service).where(Service.slug == "icloud-plus")).one()
    base = {"csrf_token": csrf, "period": "monthly", "channel": "app_store", "currency": "TRY", "is_active": "on"}
    res = client.post(f"/yonetim/servisler/{service.id}/paket-ekle", data=base | {"name": "50 GB"},
                      follow_redirects=False)
    assert res.status_code == 303
    dup = client.post(f"/yonetim/servisler/{service.id}/paket-ekle", data=base | {"name": "50 GB"})
    assert dup.status_code == 400 and "zaten var" in dup.text

    added = seeded.scalars(select(Plan).where(Plan.service_id == service.id, Plan.channel == "app_store", Plan.name == "50 GB")).one()
    note = base | {"name": "50 GB", "public_note": "Müzik dahil", "manual_check": "on"}
    assert client.post(f"/yonetim/paketler/{added.id}", data=note, follow_redirects=False).status_code == 303
    seeded.refresh(added)
    assert added.public_note == "Müzik dahil" and added.manual_check
    assert "Müzik dahil" in client.get(f"/yonetim/paketler/{added.id}").text
    assert client.post(f"/yonetim/paketler/{added.id}", data=note | {"public_note": "x" * 301}).status_code == 400

    priced = seeded.scalars(select(Plan).where(Plan.service_id == service.id, Plan.name == "200 GB")).one()
    res = client.post(f"/yonetim/paketler/{priced.id}", data={
        "csrf_token": csrf, "name": "200 GB", "period": "monthly", "channel": "web", "currency": "USD", "is_active": "on",
    })
    assert res.status_code == 400 and "para birimi değiştirilemez" in res.text


def test_create_category(client, seeded, admin, clock):
    csrf = login(client, admin[1], clock)
    res = client.post("/yonetim/kategoriler/yeni", data={
        "csrf_token": csrf, "name": "Haber", "slug": "haber", "color": "#a3b4c5", "sort_order": "20",
    }, follow_redirects=False)
    assert res.status_code == 303
    assert client.get("/kategori/haber").status_code == 200
    bad = client.post("/yonetim/kategoriler/yeni", data={
        "csrf_token": csrf, "name": "X", "slug": "x", "color": "red;}", "sort_order": "1",
    })
    assert bad.status_code == 400 and "#RRGGBB" in bad.text


def test_admin_escapes_html(client, seeded, admin, clock):
    login(client, admin[1], clock)
    service = seeded.scalars(select(Service).where(Service.slug == "netflix")).one()
    service.name = "<script>alert(1)</script>"
    seeded.flush()
    html = client.get("/yonetim/servisler").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


# ---------- Kanıt dosyası ----------


def test_evidence_is_served_as_plain_text_and_confined(client, seeded, admin, clock, tmp_path, monkeypatch):
    login(client, admin[1], clock)
    monkeypatch.setattr("app.routers.admin.EVIDENCE_DIR", tmp_path.resolve())
    (tmp_path / "netflix.html").write_text("<script>alert(1)</script>", encoding="utf-8")
    point = pending_point(seeded, "netflix", "Temel")
    point.evidence_path = "netflix.html"
    seeded.flush()

    res = client.get(f"/yonetim/kanit/{point.id}")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/plain")
    assert res.headers["content-security-policy"] == "sandbox"

    # Sıkıştırılmış kopya aynı kayıtla açılır
    evidence.save(tmp_path, "2026-12-24/netflix.html", "Aylık ₺259,99")
    point.evidence_path = "2026-12-24/netflix.html"
    seeded.flush()
    res = client.get(f"/yonetim/kanit/{point.id}")
    assert res.status_code == 200 and res.text == "Aylık ₺259,99"
    assert res.headers["content-type"].startswith("text/plain") and res.headers["content-security-policy"] == "sandbox"

    point.evidence_path = "../../etc/passwd"
    seeded.flush()
    assert client.get(f"/yonetim/kanit/{point.id}").status_code == 404


# ---------- İlk admin komutu ----------


def test_create_admin_command(db: Session, connection, monkeypatch, capsys):
    monkeypatch.setattr(create_admin, "SessionLocal",
                        sessionmaker(bind=connection, join_transaction_mode="create_savepoint"))
    answers = iter(["kisa", "kisa", PASSWORD, "farkli-sifre-1234", PASSWORD, PASSWORD])
    assert create_admin.main(["--email", "Yeni@Ornek.com"], prompt=lambda _: next(answers)) == 0
    out = capsys.readouterr()
    assert "Admin oluşturuldu: yeni@ornek.com" in out.out
    assert "Anahtar: " in out.out
    assert any(ch in out.out for ch in "█▀▄")  # terminalde QR kod
    assert "en az 12 karakter" in out.err and "eşleşmiyor" in out.err

    user = db.scalars(select(AdminUser).where(AdminUser.email == "yeni@ornek.com")).one()
    secret = re.search(r"Anahtar: (\w+)", out.out).group(1)
    assert secret not in user.totp_secret_encrypted and auth.decrypt_secret(user.totp_secret_encrypted) == secret
    assert auth.verify_password(user.password_hash, PASSWORD)

    again = iter([PASSWORD, PASSWORD])
    assert create_admin.main(["--email", "yeni@ornek.com"], prompt=lambda _: next(again)) == 1
    assert "zaten kayıtlı" in capsys.readouterr().err


def test_create_admin_reset_closes_sessions(db: Session, admin, clock):
    user, old_secret = admin
    auth.create_session(db, user, auth.SessionStage.ACTIVE, T0)
    _, new_secret = create_admin.setup_admin(db, EMAIL, "yeni-sifre-123456", reset=True)
    assert new_secret != old_secret
    assert db.scalars(select(AdminSession)).all() == []


def test_create_admin_requires_encryption_key(monkeypatch, capsys):
    monkeypatch.setattr(get_settings(), "totp_encryption_key", SecretStr(""))
    assert create_admin.main(["--email", "a@b.co"], prompt=lambda _: pytest.fail("şifre sorulmamalı")) == 1
    assert "TOTP_ENCRYPTION_KEY" in capsys.readouterr().err
