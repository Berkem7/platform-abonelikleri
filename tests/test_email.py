"""Gmail/Resend ile e-posta gönderimi ve kurulum komutu (gerçek istek atılmaz)."""

import json
import smtplib
import stat

import httpx
import pytest

from app.config import get_settings
from app.email.sender import RESEND_URL, EmailError, EmailMessage, GmailBackend, ResendBackend, get_backend
from scripts import setup_email

MESSAGE = EmailMessage("ornek.admin@gmail.com", "[Zam] Netflix", "Gövde: 389,99 ₺ → 429,99 ₺")
KEY = "re_deneme_anahtari"
PASSWORD = "abcdefghijklmnop"


def resend(handler) -> ResendBackend:
    return ResendBackend(KEY, "Site <onboarding@resend.dev>", httpx.Client(transport=httpx.MockTransport(handler)))


def test_resend_request():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"id": "1"})

    resend(handler).send(MESSAGE)
    [request] = seen
    assert str(request.url) == RESEND_URL and request.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(request.content) == {
        "from": "Site <onboarding@resend.dev>", "to": ["ornek.admin@gmail.com"],
        "subject": MESSAGE.subject, "text": MESSAGE.body,
    }


@pytest.mark.parametrize(("status", "text"), [(401, "reddetti"), (403, "reddetti"), (422, "422"), (500, "500")])
def test_resend_errors_do_not_leak_key(status, text):
    with pytest.raises(EmailError, match=text) as error:
        resend(lambda request: httpx.Response(status, text=KEY)).send(MESSAGE)
    assert KEY not in str(error.value) and "ornek.admin" not in str(error.value)


def test_resend_unreachable():
    def offline(request):
        raise httpx.ConnectError("ağ yok")

    with pytest.raises(EmailError, match="ulaşılamadı"):
        resend(offline).send(MESSAGE)


def test_resend_requires_key(monkeypatch):
    monkeypatch.setattr(get_settings(), "email_backend", "resend")
    monkeypatch.setattr(get_settings(), "resend_api_key", type(get_settings().resend_api_key)(""))
    with pytest.raises(EmailError, match="RESEND_API_KEY"):
        get_backend()


class FakeSMTP:
    """smtplib.SMTP_SSL yerine: bağlantı kurmaz, yapılanları kaydeder."""

    login_error: Exception | None = None

    def __init__(self):
        self.calls = []

    def __call__(self, host, port, timeout, context):
        self.calls.append((host, port, context.check_hostname))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def login(self, user, password):
        if self.login_error:
            raise self.login_error
        self.calls.append((user, password))

    def send_message(self, mime):
        self.mime = mime


def test_gmail_sends_over_tls_with_turkish_text():
    smtp = FakeSMTP()
    GmailBackend("ornek.admin@gmail.com", PASSWORD, "Platform Abonelikleri", smtp).send(MESSAGE)
    assert smtp.calls == [("smtp.gmail.com", 465, True), ("ornek.admin@gmail.com", PASSWORD)]
    assert smtp.mime["To"] == MESSAGE.to and smtp.mime["Subject"] == MESSAGE.subject
    assert "ornek.admin@gmail.com" in smtp.mime["From"]
    assert smtp.mime.get_content().strip() == MESSAGE.body
    assert smtp.mime.as_bytes()  # ₺ ve Türkçe harfler gönderilebilir biçime çevrilir


@pytest.mark.parametrize(("error", "text"), [
    (smtplib.SMTPAuthenticationError(535, PASSWORD.encode()), "kabul etmedi"),
    (OSError("ağ yok"), "gönderilemedi"),
])
def test_gmail_errors_do_not_leak_password(error, text):
    smtp = FakeSMTP()
    smtp.login_error = error
    with pytest.raises(EmailError, match=text) as raised:
        GmailBackend("ornek.admin@gmail.com", PASSWORD, "Site", smtp).send(MESSAGE)
    assert PASSWORD not in str(raised.value) and "ornek.admin" not in str(raised.value)


def test_gmail_requires_settings(monkeypatch):
    monkeypatch.setattr(get_settings(), "email_backend", "gmail")
    monkeypatch.setattr(get_settings(), "gmail_address", "")
    with pytest.raises(EmailError, match="setup_email"):
        get_backend()


class FakeBackend:
    error: str | None = None
    sent: list = []

    def __init__(self, address, password, sender_name):
        pass

    def send(self, message):
        if self.error:
            raise EmailError(self.error)
        self.sent.append(message)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_notify_email", "ornek.admin@gmail.com")
    monkeypatch.setattr(FakeBackend, "sent", [])
    path = tmp_path / ".env"
    path.write_text("# açıklama\nDB_PASSWORD=gizli=1\nEMAIL_BACKEND=console\n", encoding="utf-8")
    return path


def test_setup_sends_test_mail_and_updates_env(env, capsys):
    assert setup_email.main(lambda _: " abcd efgh\xa0ijkl mnop\n", FakeBackend, env) == 0
    assert env.read_text(encoding="utf-8") == (
        f"# açıklama\nDB_PASSWORD=gizli=1\nEMAIL_BACKEND=gmail\n"
        f"GMAIL_ADDRESS=ornek.admin@gmail.com\nGMAIL_APP_PASSWORD={PASSWORD}\n"
    )
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert len(FakeBackend.sent) == 1 and PASSWORD not in capsys.readouterr().out


def test_setup_keeps_env_when_sending_fails_or_password_is_wrong(env, monkeypatch):
    before = env.read_text(encoding="utf-8")
    assert setup_email.main(lambda _: "şifrem", FakeBackend, env) == 1
    monkeypatch.setattr(FakeBackend, "error", "reddedildi")
    assert setup_email.main(lambda _: PASSWORD, FakeBackend, env) == 1
    assert env.read_text(encoding="utf-8") == before
