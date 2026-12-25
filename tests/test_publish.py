"""Yayın hazırlığı: ayar kontrolü, başlatıcı, yayın öncesi kontrol, konteyner dosyaları."""

import json
import re
import signal
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import BASE_DIR, Settings
from scripts import preflight, serve
from scripts.lock_requirements import closure, top_level
from tests.seeding import seed_with_dates

GOOD = {
    "app_env": "production", "site_url": "https://ornek.com.tr", "client_ip_header": "X-Real-IP", "db_user": "abonelik_app",
    "db_password": "cok-gizli-db", "totp_encryption_key": "gizli-totp-anahtari", "contact_email": "a@ornek.com.tr",
    "email_backend": "resend", "session_cookie_secure": True,
}


def production(**changes) -> Settings:
    return Settings(_env_file=None, **{**GOOD, **changes})


# ---------- Ayarlar ----------


def test_complete_production_settings_are_accepted():
    assert production().is_development is False


@pytest.mark.parametrize("change,text", [
    ({"site_url": "http://ornek.com.tr"}, "https://"),
    ({"site_url": "https://localhost"}, "https://"),
    ({"client_ip_header": ""}, "CLIENT_IP_HEADER"),
    ({"db_password": ""}, "DB_PASSWORD"),
    ({"db_user": "root"}, "root"),
    ({"totp_encryption_key": ""}, "TOTP_ENCRYPTION_KEY"),
    ({"contact_email": ""}, "CONTACT_EMAIL"),
    ({"email_backend": "console"}, "EMAIL_BACKEND"),
    ({"session_cookie_secure": False}, "SESSION_COOKIE_SECURE"),
])
def test_site_does_not_start_with_unsafe_settings(change, text):
    with pytest.raises(ValidationError, match=text) as error:
        production(**change)
    # Hata mesajı günlük dosyasına yazılır: içinde şifre olmamalı
    assert "cok-gizli-db" not in str(error.value) and "gizli-totp" not in str(error.value)


def test_data_folder_holds_everything_that_must_survive(tmp_path):
    settings = production(data_dir=str(tmp_path))
    assert settings.data_path == tmp_path and settings.backup_path == tmp_path / "yedekler"
    assert Settings(_env_file=None).data_path == BASE_DIR


# ---------- Başlatıcı ----------


def test_crashed_process_is_restarted_with_growing_waits(monkeypatch):
    class Dead:
        def poll(self):
            return 1

    started = []
    monkeypatch.setattr(serve.subprocess, "Popen", lambda *a, **k: started.append(1) or Dead())
    child = serve.Child("deneme", ["x"])
    waits = []
    now = 0.0
    child.tend(now)
    for _ in range(8):
        child.tend(now)  # öldüğünü görür
        waits.append(child.not_before - now)
        now = child.not_before
        child.tend(now)
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60] and len(started) == 9
    child.tend(now + serve.STEADY + 1)
    assert child.failures == 1  # uzun süre sağlam çalıştıysa sayaç sıfırlanır


def test_supervisor_restarts_and_stops_children(tmp_path):
    log = tmp_path / "log"
    crash = [sys.executable, "-c", f"open({str(log)!r}, 'a').write('x')"]  # hemen kapanan süreç
    steady = [sys.executable, "-c", "import time; time.sleep(60)"]
    children = [serve.Child("çöken", crash), serve.Child("sağlam", steady)]
    before = {n: signal.getsignal(n) for n in (signal.SIGTERM, signal.SIGINT)}
    threading.Timer(2.2, signal.raise_signal, [signal.SIGTERM]).start()
    try:
        started = time.monotonic()
        serve.supervise(children, every=0.05)
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
    assert time.monotonic() - started < 10
    assert len(log.read_text()) >= 2 and children[1].process.poll() is not None


def test_site_does_not_open_before_the_database_is_ready(monkeypatch):
    codes = iter([1, 1, 0])
    monkeypatch.setattr(serve.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": next(codes)})())
    assert serve.migrate(sleep=lambda _: None)
    monkeypatch.setattr(serve.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 1})())
    assert not serve.migrate(sleep=lambda _: None)


# ---------- Yayın öncesi kontrol ----------


def marks(lines) -> dict[str, str]:
    return {text: mark for mark, text in lines}


def test_preflight_settings(monkeypatch):
    monkeypatch.setattr(preflight.shutil, "which", lambda *a, **k: None)
    found = marks(preflight.check_settings(production(email_backend="gmail", backup_enabled=True)))
    assert [m for t, m in found.items() if "mysqldump" in t] == [preflight.BAD]
    assert [m for t, m in found.items() if "gmail" in t] == [preflight.WARN]
    assert preflight.BAD in marks(preflight.check_settings(Settings(_env_file=None))).values()


def test_preflight_database(db: Session):
    empty = marks(preflight.check_database(db))
    assert empty["Veritabanı tabloları güncel."] == preflight.OK
    assert sum(m == preflight.BAD for m in empty.values()) == 2  # yönetici ve paket yok
    seed_with_dates(db)
    assert any("paketin" in text for text in marks(preflight.check_database(db)))


def site(**changes) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.url.scheme == "http":
            return httpx.Response(301, headers={"location": "https://ornek.com.tr/"})
        if path in changes:
            return changes[path]
        if path == "/yonetim":
            return httpx.Response(303)
        if path == "/yonetim/giris":
            return httpx.Response(200, headers={"set-cookie": "__Host-yonetim-giris=x; HttpOnly; Path=/; SameSite=lax; Secure"})
        return httpx.Response(200 if path in ("/", "/saglik") else 404, headers={h: "x" for h in preflight.HEADERS})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_preflight_looks_at_the_live_site(capsys):
    assert preflight.report(preflight.check_site(site(), "https://ornek.com.tr"))
    for path, answer in {"/.env": httpx.Response(200), "/yonetim": httpx.Response(200), "/": httpx.Response(200),
                         "/saglik": httpx.Response(503), "/yonetim/giris": httpx.Response(200)}.items():
        assert not preflight.report(preflight.check_site(site(**{path: answer}), "https://ornek.com.tr")), path
    assert preflight.main(["http://ornek.com.tr"]) == 1
    assert "https://" in capsys.readouterr().out


# ---------- Dosyalar ----------


def test_locked_versions_match_requirements():
    lock = (BASE_DIR / "requirements.lock").read_text()
    locked = dict(re.findall(r"^([a-z0-9-]+)==(\S+) ", lock, re.M))
    assert locked == closure(), "requirements.txt değişti: .venv/bin/python -m scripts.lock_requirements"
    for need in top_level():
        assert need.name == "pytest" or need.specifier.contains(locked[re.sub(r"[-_.]+", "-", need.name).lower()])
    assert "pytest" not in locked and all("--hash=sha256:" in block for block in re.split(r"\n(?=[a-z])", lock)[1:])


def test_container_never_contains_secrets_or_personal_data():
    ignored = (BASE_DIR / ".dockerignore").read_text().splitlines()
    assert {".env", ".env.*", ".git", "evidence", "uploads", "yedekler"} <= set(ignored)
    dockerfile = (BASE_DIR / "Dockerfile").read_text()
    assert "APP_ENV=production" in dockerfile and "setpriv --reuid=site" in dockerfile and "requirements.lock" in dockerfile
    assert not re.search(r"(PASSWORD|SECRET|API_KEY|ENCRYPTION_KEY)=", dockerfile)
    config = json.loads((BASE_DIR / "railway.json").read_text())
    assert config["deploy"]["healthcheckPath"] == "/saglik" and Path(BASE_DIR / config["build"]["dockerfilePath"]).is_file()
