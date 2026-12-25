"""E-posta gönderimi tek bu modülden yapılır; servis EMAIL_BACKEND ayarıyla değişir.

- console: gönderilmez, terminale ve log'a yazılır (geliştirme; şu anki varsayılan)
- memory: testler için, gönderilenler listede tutulur
- gmail: admin'in kendi Gmail hesabından gönderilir (GMAIL_ADDRESS, GMAIL_APP_PASSWORD)
- resend: Resend API ile gerçekten gönderilir (RESEND_API_KEY)
"""

import logging
import re
import smtplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr

import httpx

from app.config import get_settings

logger = logging.getLogger("app.email")


GMAIL_HOST, GMAIL_PORT = "smtp.gmail.com", 465
RESEND_URL = "https://api.resend.com/emails"


class EmailError(Exception):
    """E-posta gönderilemedi. Mesajda şifre, API anahtarı veya tam e-posta adresi bulunmaz."""


class RecipientRefusedError(EmailError):
    """Alıcı adresi reddedildi (yok veya hatalı): aynı adrese yeniden denemek işe yaramaz."""


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    body: str


def mask_email(address: str) -> str:
    """Loglarda e-posta adresi maskelenir: ornek.admin@gmail.com → o***@gmail.com"""
    return re.sub(r"^(.)[^@]*(@.*)$", r"\1***\2", address)


class ConsoleBackend:
    def send(self, message: EmailMessage) -> None:
        logger.info("E-posta (gönderilmedi, console): %s → %s", message.subject, mask_email(message.to))
        print(f"\n--- E-POSTA (console, gönderilmedi) ---\nKime: {mask_email(message.to)}\n"
              f"Konu: {message.subject}\n\n{message.body}\n--- E-POSTA SONU ---\n")


class MemoryBackend:
    def __init__(self) -> None:
        self.outbox: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> None:
        self.outbox.append(message)


class GmailBackend:
    """Gmail SMTP (TLS). Normal hesap şifresi değil, Google "uygulama şifresi" kullanılır."""

    def __init__(self, address: str, app_password: str, sender_name: str, connect: Callable = smtplib.SMTP_SSL) -> None:
        if not address or not app_password:
            raise EmailError("Gmail ayarı eksik. Kurulum: .venv/bin/python -m scripts.setup_email")
        self._address, self._password, self._name, self._connect = address, app_password, sender_name, connect

    def send(self, message: EmailMessage) -> None:
        mime = MimeMessage()
        mime["From"], mime["To"] = formataddr((self._name, self._address)), message.to
        mime["Subject"] = message.subject
        mime.set_content(message.body)
        try:
            with self._connect(GMAIL_HOST, GMAIL_PORT, timeout=15, context=ssl.create_default_context()) as smtp:
                smtp.login(self._address, self._password)
                smtp.send_message(mime)
        except smtplib.SMTPAuthenticationError as exc:
            raise EmailError("Gmail uygulama şifresini kabul etmedi (yanlış veya iptal edilmiş).") from exc
        except smtplib.SMTPRecipientsRefused as exc:
            raise RecipientRefusedError("Gmail alıcı adresini kabul etmedi.") from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise EmailError(f"Gmail ile gönderilemedi: {type(exc).__name__}") from exc
        logger.info("E-posta gönderildi: %s → %s", message.subject, mask_email(message.to))


class ResendBackend:
    def __init__(self, api_key: str, sender: str, client: httpx.Client | None = None) -> None:
        if not api_key:
            raise EmailError("RESEND_API_KEY .env'de tanımlı değil.")
        self._api_key, self._sender, self._client = api_key, sender, client

    def send(self, message: EmailMessage) -> None:
        payload = {"from": self._sender, "to": [message.to], "subject": message.subject, "text": message.body}
        post = self._client.post if self._client else httpx.post
        try:
            res = post(RESEND_URL, json=payload, headers={"Authorization": f"Bearer {self._api_key}"}, timeout=15)
        except httpx.HTTPError as exc:
            raise EmailError(f"Resend'e ulaşılamadı: {type(exc).__name__}") from exc
        if res.status_code in (401, 403):
            raise EmailError(
                f"Resend isteği reddetti (HTTP {res.status_code}): anahtar yanlış veya gönderici/alıcı adresine izin yok. "
                "Deneme göndericisi sadece Resend hesabının açıldığı adrese gönderebilir."
            )
        if res.status_code >= 400:
            raise EmailError(f"Resend hata döndürdü (HTTP {res.status_code}).")
        logger.info("E-posta gönderildi: %s → %s", message.subject, mask_email(message.to))


_memory = MemoryBackend()


def get_backend():
    name = get_settings().email_backend
    if name == "console":
        return ConsoleBackend()
    if name == "memory":
        return _memory
    settings = get_settings()
    if name == "gmail":
        return GmailBackend(settings.gmail_address, settings.gmail_app_password.get_secret_value(), settings.site_name)
    if name == "resend":
        return ResendBackend(settings.resend_api_key.get_secret_value(), settings.email_from)
    raise ValueError(f"Bilinmeyen EMAIL_BACKEND: {name!r} (console, gmail, resend veya memory)")


def send_email(to: str, subject: str, body: str) -> None:
    get_backend().send(EmailMessage(to=to, subject=subject, body=body))


def try_send_email(to: str, subject: str, body: str) -> bool:
    """Bildirimler için: gönderilemezse log'a yazar ama çağıran işi (ör. fiyat kaydını) bozmaz."""
    try:
        send_email(to, subject, body)
    except EmailError as exc:
        logger.error("E-posta gönderilemedi (%s): %s", subject, exc)
        return False
    return True


def memory_outbox() -> list[EmailMessage]:
    return _memory.outbox
