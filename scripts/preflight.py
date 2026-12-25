"""Yayın öncesi son kontrol. Hiçbir şeyi değiştirmez.

    .venv/bin/python -m scripts.preflight                      # ayarlar, veritabanı, programlar
    .venv/bin/python -m scripts.preflight https://site.com     # yayındaki siteye dışarıdan bakar

Çıkış kodu: 0 hazır, 1 düzeltilecek sorun var. Uyarılar (!) yayını engellemez.
"""

import argparse
import shutil
import sys
from collections.abc import Iterator
from urllib.parse import urlsplit

import httpx
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import BASE_DIR, Settings
from app.models import AdminUser, Plan, PricePoint, Service
from app.models.enums import PriceStatus

OK, WARN, BAD = "✓", "!", "✗"
Line = tuple[str, str]
HEADERS = ("content-security-policy", "strict-transport-security", "x-content-type-options", "x-frame-options",
           "referrer-policy", "cross-origin-opener-policy")
HIDDEN = ("/.env", "/.git/config", "/docs", "/openapi.json", "/evidence/", "/yedekler/", "/uploads/")


def check_settings(settings: Settings) -> Iterator[Line]:
    if settings.is_development:
        yield BAD, "APP_ENV=development: yayında APP_ENV=production olmalı (güvenlik kontrolleri o zaman devreye girer)."
    else:
        yield OK, "Yayın ayarları tam."
    if settings.email_backend == "gmail":
        yield WARN, ("EMAIL_BACKEND=gmail: alarm kuran ziyaretçi senin Gmail adresini görür ve bazı sunucular Gmail'e "
                     "bağlantıyı kapatır. Yayında resend önerilir.")
    if settings.email_backend == "resend" and settings.email_from.endswith("@resend.dev>"):
        yield WARN, "EMAIL_FROM hâlâ deneme göndericisi: e-posta sadece kendi Resend adresine gider, ziyaretçiye gitmez."
    if settings.data_path == BASE_DIR:
        yield WARN, "DATA_DIR boş: kanıtlar ve yedekler proje klasöründe durur, her yeni sürümde silinebilir."
    if settings.backup_enabled and shutil.which("mysqldump", path=settings.mysql_bin_dir or None) is None:
        yield BAD, "mysqldump bulunamadı: günlük yedek alınamaz."


def check_database(db: Session) -> Iterator[Line]:
    head = ScriptDirectory.from_config(Config(str(BASE_DIR / "alembic.ini"))).get_current_head()
    current = MigrationContext.configure(db.connection()).get_current_revision()
    yield (OK, "Veritabanı tabloları güncel.") if current == head else (BAD, f"Veritabanı eski: {current} (olması gereken {head}).")
    admins = db.scalar(select(func.count()).select_from(AdminUser))
    yield (OK, f"Yönetici hesabı var ({admins}).") if admins else (BAD, "Yönetici hesabı yok: scripts.create_admin")
    priced = select(PricePoint.id).where(PricePoint.plan_id == Plan.id, PricePoint.status == PriceStatus.APPROVED).exists()
    active = select(func.count()).select_from(Plan).join(Service).where(Plan.is_active, Service.is_active)
    total, missing = db.scalar(active), db.scalar(active.where(~priced))
    if not total:
        yield BAD, "Hiç paket yok: veritabanı yedeği yüklenmemiş."
    else:
        yield (OK, f"{total} paketin hepsinin onaylı fiyatı var.") if not missing else (WARN, f"{missing} paketin fiyatı yok.")


def check_site(client: httpx.Client, address: str) -> Iterator[Line]:
    try:
        home = client.get(address + "/")
        health = client.get(address + "/saglik")
    except httpx.HTTPError as exc:
        yield BAD, f"Site açılmadı: {type(exc).__name__}"
        return
    yield (OK if home.status_code == 200 else BAD), f"Ana sayfa: HTTP {home.status_code}"
    yield (OK if health.status_code == 200 else BAD), f"Veritabanı bağlantısı: HTTP {health.status_code}"
    missing = [h for h in HEADERS if h not in home.headers]
    yield (BAD, "Eksik güvenlik başlığı: " + ", ".join(missing)) if missing else (OK, "Güvenlik başlıkları tam.")
    login = client.get(address + "/yonetim/giris").headers.get("set-cookie", "")
    safe = login.startswith("__Host-") and all(word in login.lower() for word in ("secure", "httponly", "samesite=lax"))
    yield (OK if safe else BAD), "Yönetim çerezi güvenli." if safe else "Yönetim çerezi güvenli değil (SESSION_COOKIE_SECURE, HTTPS)."
    closed = client.get(address + "/yonetim")
    yield (OK, "Yönetim paneli girişsiz açılmıyor.") if closed.status_code == 303 else (BAD, f"/yonetim: HTTP {closed.status_code}")
    leaks = [path for path in HIDDEN if client.get(address + path).status_code == 200]
    yield (BAD, "Dışarıdan açılmaması gereken adres açılıyor: " + ", ".join(leaks)) if leaks else (OK, "Gizli dosyalar kapalı.")
    plain = client.get(address.replace("https://", "http://", 1) + "/")
    redirected = plain.is_redirect and plain.headers.get("location", "").startswith("https://")
    yield (OK, "http:// adresi https:// adresine yönleniyor.") if redirected else (WARN, "http:// adresi https:// adresine yönlenmiyor.")


def report(lines: Iterator[Line]) -> bool:
    good = True
    for mark, text in lines:
        print(f"{mark} {text}")
        good = good and mark != BAD
    return good


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Yayın öncesi kontrol")
    parser.add_argument("adres", nargs="?", help="yayındaki sitenin adresi (https://…)")
    address = parser.parse_args(argv).adres
    if address:
        if urlsplit(address).scheme != "https":
            print(f"{BAD} Adres https:// ile başlamalı.")
            return 1
        with httpx.Client(timeout=20, follow_redirects=False) as client:
            return 0 if report(check_site(client, address.rstrip("/"))) else 1
    try:
        settings = Settings()
    except ValidationError as exc:
        for error in exc.errors(include_input=False, include_context=False):
            print(f"{BAD} {error['msg'].removeprefix('Value error, ')}")
        return 1
    good = report(check_settings(settings))
    from app.db import SessionLocal  # ayarlar geçerliyse bağlanılır

    try:
        with SessionLocal() as db:
            good = report(check_database(db)) and good
    except SQLAlchemyError as exc:
        print(f"{BAD} Veritabanına bağlanılamadı: {type(exc).__name__}")
        good = False
    print("\nHazır." if good else "\nDüzeltilecek sorunlar var.")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
