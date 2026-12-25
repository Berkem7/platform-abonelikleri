"""Admin kimlik doğrulama: argon2 şifre, TOTP, oturum, CSRF ve geçici kilit.

Kurallar:
- Şifreler argon2 ile hash'lenir; TOTP sırrı Fernet ile şifreli saklanır.
- Oturum anahtarı cookie'de durur; veritabanında sadece SHA-256 özeti tutulur.
- Şifre doğruysa 5 dakikalık "kod bekleniyor" oturumu açılır; TOTP doğrulanınca bu oturum
  silinir ve yeni bir tam oturum açılır (oturum sabitleme saldırısına karşı). Tam oturum 8 saat sürer.
- 5 başarısız denemede (şifre veya kod) hesap 15 dakika kilitlenir. Aynı anda gelen denemeler de tek tek sayılır.
- Aynı TOTP kodu iki kez kabul edilmez.
"""

import hashlib
import hmac
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AdminSession, AdminUser, SessionStage
from app.models.base import utcnow

SESSION_TTL = timedelta(hours=8)
PENDING_TTL = timedelta(minutes=5)
MAX_FAILED_ATTEMPTS = 5
LOCK_DURATION = timedelta(minutes=15)
MIN_PASSWORD_LENGTH = 12
TOTP_INTERVAL = 30
TOTP_ISSUER = "Platform Abonelikleri"

_hasher = PasswordHasher()
# Kayıtlı olmayan e-postada da aynı sürede cevap vermek için sahte hash
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))
_TOTP_CODE = re.compile(r"^\d{6}$")


# Her şifre hesabı 64 MB bellek kullanır: yüzlerce sahte giriş aynı anda gelirse sunucunun belleği dolmasın
_hash_slots = threading.BoundedSemaphore(3)


class TooBusy(Exception):
    """Şu anda çok fazla giriş denemesi var."""


class ConfigurationError(RuntimeError):
    """Eksik veya hatalı ayar (ör. TOTP_ENCRYPTION_KEY)."""


# ---------- Şifre ----------


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Şifre en az {MIN_PASSWORD_LENGTH} karakter olmalı.")
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if not _hash_slots.acquire(blocking=False):  # beklemek sitenin iş parçacıklarını tüketirdi
        raise TooBusy
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
    finally:
        _hash_slots.release()


# ---------- TOTP sırrının şifrelenmesi ----------


def _fernet() -> Fernet:
    key = get_settings().totp_encryption_key.get_secret_value()
    if not key:
        raise ConfigurationError(
            "TOTP_ENCRYPTION_KEY .env dosyasında tanımlı değil. Üretmek için: "
            '.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
        )
    try:
        return Fernet(key.encode())
    except ValueError as exc:
        raise ConfigurationError("TOTP_ENCRYPTION_KEY geçerli bir Fernet anahtarı değil.") from exc


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ConfigurationError("TOTP sırrı çözülemedi: TOTP_ENCRYPTION_KEY değişmiş olabilir.") from exc


# ---------- TOTP ----------


def new_totp_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=TOTP_ISSUER)


def verify_totp(admin: AdminUser, code: str, now: datetime) -> bool:
    """±1 zaman adımı (30 sn) tolerans; daha önce kullanılmış adımlar reddedilir."""
    code = code.replace(" ", "")
    if not _TOTP_CODE.match(code) or not admin.totp_secret_encrypted:
        return False
    totp = pyotp.TOTP(decrypt_secret(admin.totp_secret_encrypted))
    current_step = int(now.timestamp()) // TOTP_INTERVAL
    for step in (current_step - 1, current_step, current_step + 1):
        if admin.totp_last_step is not None and step <= admin.totp_last_step:
            continue
        if hmac.compare_digest(totp.generate_otp(step), code):
            admin.totp_last_step = step
            return True
    return False


# ---------- Kilit ----------


def lock_row(db: Session, admin: AdminUser) -> None:
    """Admin kaydını işlem bitene kadar kilitler ve güncel hâlini okur.

    Kilit olmazsa aynı anda gelen 100 deneme sayacı aynı değerden okur, hepsi "1. hata" sayılırdı.
    """
    db.refresh(admin, with_for_update=True)


def is_locked(admin: AdminUser, now: datetime) -> bool:
    return admin.locked_until is not None and admin.locked_until > now


def register_failure(db: Session, admin: AdminUser, now: datetime) -> None:
    admin.failed_login_count += 1
    if admin.failed_login_count >= MAX_FAILED_ATTEMPTS:
        admin.locked_until = now + LOCK_DURATION
        admin.failed_login_count = 0
        # Yarım kalmış girişler kapanır. Açık oturum kapanmaz: yoksa e-postayı bilen herkes admin'i dışarı atabilirdi
        db.execute(delete(AdminSession).where(
            AdminSession.admin_id == admin.id, AdminSession.stage == SessionStage.PASSWORD_OK))


def register_success(admin: AdminUser, now: datetime) -> None:
    admin.failed_login_count = 0
    admin.locked_until = None
    admin.last_login_at = now


# ---------- Oturum ----------


def _token_hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode()).hexdigest()


@dataclass(frozen=True)
class NewSession:
    raw_token: str  # sadece cookie'ye yazılır
    session: AdminSession


def create_session(db: Session, admin: AdminUser, stage: SessionStage, now: datetime) -> NewSession:
    db.execute(delete(AdminSession).where(AdminSession.expires_at <= now))  # süresi dolanları temizle
    raw = secrets.token_urlsafe(32)
    session = AdminSession(
        token_hash=_token_hash(raw),
        admin=admin,
        stage=stage,
        csrf_token=secrets.token_urlsafe(32),
        created_at=now,
        expires_at=now + (SESSION_TTL if stage == SessionStage.ACTIVE else PENDING_TTL),
    )
    db.add(session)
    db.flush()
    return NewSession(raw, session)


def get_session(db: Session, raw_token: str | None, stage: SessionStage, now: datetime) -> AdminSession | None:
    if not raw_token or len(raw_token) > 200:
        return None
    session = db.scalars(
        select(AdminSession).where(AdminSession.token_hash == _token_hash(raw_token))
    ).one_or_none()
    if session is None or session.stage != stage:
        return None
    if session.expires_at <= now:
        db.delete(session)
        db.flush()
        return None
    return session


def end_session(db: Session, session: AdminSession) -> None:
    db.delete(session)
    db.flush()


# ---------- CSRF ----------


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def csrf_matches(expected: str | None, submitted: str | None) -> bool:
    if not expected or not submitted:
        return False
    return hmac.compare_digest(expected.encode(), submitted.encode())


def now() -> datetime:
    return utcnow()
