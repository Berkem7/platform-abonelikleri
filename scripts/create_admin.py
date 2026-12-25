"""Admin kullanıcısı oluşturur (veya --sifirla ile şifresini ve iki adımlı doğrulamasını yeniler).

Kullanım:
    .venv/bin/python -m scripts.create_admin --email admin@ornek.com
    .venv/bin/python -m scripts.create_admin --email admin@ornek.com --sifirla

Şifre ekranda görünmeden iki kez sorulur (en az 12 karakter). Sonunda Google Authenticator
gibi bir uygulamayla okutulacak QR kod ve elle girilebilecek kurulum anahtarı gösterilir.
"""

import argparse
import getpass
import re
import sys
from collections.abc import Callable

import qrcode
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import AdminSession, AdminUser
from app.services.auth import (
    MIN_PASSWORD_LENGTH,
    ConfigurationError,
    encrypt_secret,
    hash_password,
    new_totp_secret,
    provisioning_uri,
)

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def ask_password(prompt: Callable[[str], str] = getpass.getpass) -> str:
    while True:
        first = prompt(f"Şifre (en az {MIN_PASSWORD_LENGTH} karakter): ")
        if len(first) < MIN_PASSWORD_LENGTH:
            print(f"Şifre en az {MIN_PASSWORD_LENGTH} karakter olmalı.", file=sys.stderr)
            continue
        if prompt("Şifre (tekrar): ") != first:
            print("Şifreler eşleşmiyor, tekrar deneyin.", file=sys.stderr)
            continue
        return first


def setup_admin(db: Session, email: str, password: str, reset: bool) -> tuple[AdminUser, str]:
    """Admin'i oluşturur/sıfırlar. (admin, düz TOTP sırrı) döner; sır sadece kurulumda gösterilir."""
    admin = db.scalars(select(AdminUser).where(AdminUser.email == email)).one_or_none()
    if admin is not None and not reset:
        raise ValueError(f"{email} zaten kayıtlı. Şifreyi ve doğrulamayı yenilemek için --sifirla ekleyin.")
    if admin is None and reset:
        raise ValueError(f"{email} kayıtlı değil; --sifirla olmadan çalıştırın.")

    secret = new_totp_secret()
    if admin is None:
        admin = AdminUser(email=email)
        db.add(admin)
    else:
        db.flush()
        db.execute(delete(AdminSession).where(AdminSession.admin_id == admin.id))  # eski oturumlar kapanır
    admin.password_hash = hash_password(password)
    admin.totp_secret_encrypted = encrypt_secret(secret)
    admin.totp_last_step = None
    admin.failed_login_count = 0
    admin.locked_until = None
    db.flush()
    return admin, secret


def print_qr(uri: str) -> None:
    qr = qrcode.QRCode(border=2)
    qr.add_data(uri)
    qr.make(fit=True)
    qr.print_ascii(invert=True)


def main(argv: list[str] | None = None, prompt: Callable[[str], str] = getpass.getpass) -> int:
    parser = argparse.ArgumentParser(description="Admin kullanıcısı oluşturur.")
    parser.add_argument("--email", required=True)
    parser.add_argument("--sifirla", action="store_true", help="var olan admin'in şifresini ve TOTP'sini yeniler")
    args = parser.parse_args(argv)

    email = args.email.strip().lower()
    if not _EMAIL.match(email) or len(email) > 254:
        print("Geçerli bir e-posta adresi girin.", file=sys.stderr)
        return 1

    try:
        encrypt_secret("kontrol")  # anahtar eksikse şifre sormadan dur
    except ConfigurationError as exc:
        print(exc, file=sys.stderr)
        return 1

    password = ask_password(prompt)
    try:
        with SessionLocal() as db, db.begin():
            database = db.get_bind().engine.url.database
            admin, secret = setup_admin(db, email, password, args.sifirla)
            admin_email = admin.email
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1

    uri = provisioning_uri(secret, admin_email)
    print(f"\nVeritabanı: {database}")
    print(f"Admin {'güncellendi' if args.sifirla else 'oluşturuldu'}: {admin_email}\n")
    print("Telefonunuzdaki Authenticator uygulamasıyla bu QR kodu okutun:\n")
    print_qr(uri)
    print("QR okutamıyorsanız uygulamada 'Kurulum anahtarı gir' seçeneğine şunu yazın:")
    print(f"  Hesap: {admin_email}")
    print(f"  Anahtar: {secret}")
    print("  Tür: Zamana dayalı\n")
    print("Bu anahtar bir daha gösterilmez. Ekranı kapatmadan önce uygulamaya eklediğinizden emin olun.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
