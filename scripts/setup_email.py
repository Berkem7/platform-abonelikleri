"""Gmail ile e-posta gönderimini kurar: uygulama şifresini sorar, deneme e-postası atar, .env'e yazar.

Kullanım:
    .venv/bin/python -m scripts.setup_email

Gönderen ve alan aynı hesaptır (ADMIN_NOTIFY_EMAIL). Normal Gmail şifresi değil, Google'ın verdiği
16 harfli uygulama şifresi kullanılır: https://myaccount.google.com/apppasswords (2 Adımlı Doğrulama gerekir).
Şifre yazılırken ekranda görünmez. Deneme e-postası gönderilemezse .env değiştirilmez.
"""

import getpass
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

from app.config import BASE_DIR, get_settings
from app.email.sender import EmailError, EmailMessage, GmailBackend, mask_email


def write_env(path: Path, values: dict[str, str]) -> None:
    """Verilen anahtarları günceller (yoksa ekler), diğer satırlara dokunmaz. Dosyayı sadece sahibi okuyabilir."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    remaining = dict(values)
    for index, line in enumerate(lines):
        name = line.split("=", 1)[0].strip()
        if name in values:
            lines[index] = f"{name}={values[name]}"
            remaining.pop(name, None)
    lines += [f"{name}={value}" for name, value in remaining.items()]
    temporary = path.with_name(path.name + ".yeni")
    temporary.touch(mode=0o600)
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main(
    prompt: Callable[[str], str] = getpass.getpass,
    backend: Callable[[str, str, str], GmailBackend] = GmailBackend,
    env_path: Path = BASE_DIR / ".env",
) -> int:
    settings = get_settings()
    to = settings.admin_notify_email
    if not to:
        print("Önce .env dosyasına ADMIN_NOTIFY_EMAIL yazılmalı.", file=sys.stderr)
        return 1
    print(f"Bildirimler şu adrese gidecek: {to}")
    print("Google'ın verdiği 16 harfli uygulama şifresini yapıştırıp Enter'a basın (ekranda görünmez).")
    password = re.sub(r"\s", "", prompt("Uygulama şifresi: "))  # Google dörtlü gruplar halinde boşluklu gösterir
    if not re.fullmatch(r"[a-z]{16}", password):
        print("Bu bir uygulama şifresine benzemiyor (16 küçük harf olmalı; normal Gmail şifreniz değil). "
              "Hiçbir şey değiştirilmedi.", file=sys.stderr)
        return 1
    message = EmailMessage(
        to, "[Deneme] Platform Abonelikleri e-postaları çalışıyor",
        "Bu bir deneme e-postasıdır.\n\nBundan sonra bir servis zam yaptığında bu adrese haber gelecek.",
    )
    try:
        backend(to, password, settings.site_name).send(message)
    except EmailError as exc:
        print(f"Deneme e-postası gönderilemedi, .env değiştirilmedi:\n{exc}", file=sys.stderr)
        return 1
    write_env(env_path, {"EMAIL_BACKEND": "gmail", "GMAIL_ADDRESS": to, "GMAIL_APP_PASSWORD": password})
    print(f"Deneme e-postası gönderildi: {mask_email(to)} (gelen kutusunda yoksa Spam'e bakın).")
    print("Ayar kaydedildi. Son adım, işçi sürecini yeniden başlatın: bin/site yeniden isci")
    return 0


if __name__ == "__main__":
    sys.exit(main())
