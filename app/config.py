"""Uygulama ayarları. Değerler .env dosyasından ve ortam değişkenlerinden okunur."""

from functools import lru_cache
from pathlib import Path

import re
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,  # hatalı ayarda günlük dosyasına şifreler yazılmasın
    )

    app_env: str = "development"
    site_name: str = "Platform Abonelikleri"
    site_url: str = "http://localhost:8000"
    contact_email: str = ""

    # İstek yağmuruna karşı koruma (app/shield.py, app/server_guard.py)
    allowed_hosts: str = "localhost,127.0.0.1"  # sitenin açılabileceği adresler; SITE_URL'deki ad kendiliğinden eklenir
    page_rate_limit: int = Field(default=120, ge=1)  # bir adresin dakikada açabileceği sayfa
    page_cache_seconds: float = Field(default=10, ge=0)  # herkese açık sayfalar bu kadar hafızada kalır; 0: kapalı
    # Bir adresin aynı anda açık tutabileceği bağlantı (0: sınırsız; ara sunucu arkasında kendiliğinden kapalıdır)
    max_connections_per_ip: int = Field(default=60, ge=0)
    # Yayında ziyaretçinin gerçek adresini yazan başlık (Railway: X-Real-IP). Boş: hiçbir başlığa inanılmaz
    client_ip_header: str = ""
    # Kanıt kopyaları, yüklenen görüntüler ve yedekler bu klasörde durur; boş: proje klasörü. Yayında kalıcı disk
    data_dir: str = ""

    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_name: str = "abonelik"
    db_user: str = "abonelik_app"
    db_password: SecretStr = SecretStr("")
    test_db_name: str = "abonelik_test"

    # Admin paneli
    # TOTP sırlarını şifreleyen Fernet anahtarı (scripts/create_admin.py nasıl üretileceğini söyler)
    totp_encryption_key: SecretStr = SecretStr("")
    # Oturum cookie'si Secure olsun; sadece geliştirmede (APP_ENV=development) kapatılabilir
    session_cookie_secure: bool = True

    # E-posta: "console" e-postayı göndermez, terminale/log'a yazar; "gmail" ve "resend" gerçekten gönderir
    email_backend: str = "console"
    # Gmail: hesabın kendisi ve Google "uygulama şifresi" (scripts/setup_email.py .env'e yazar)
    gmail_address: str = ""
    gmail_app_password: SecretStr = SecretStr("")
    resend_api_key: SecretStr = SecretStr("")
    # Alan adı doğrulanana kadar Resend'in deneme göndericisi: sadece Resend hesabının kendi adresine gider
    email_from: str = "Platform Abonelikleri <onboarding@resend.dev>"
    # Kontrol sonuçları (değişen, şüpheli, başarısız fiyat) bu adrese bildirilir
    admin_notify_email: str = ""

    # Zamanlanmış işler (Europe/Istanbul saatiyle, SS:DD)
    check_times: str = "11:00,20:00"  # resmi sayfa kontrolleri, virgülle ayrılır
    fx_time: str = "10:00"  # TCMB döviz kuru
    # Kontrol sürerken bilgisayarı uyanık tutan komut (app/scheduler/awake.py); boşsa kullanılmaz
    keep_awake_command: str = ""

    # JavaScript ile yüklenen sayfalar (app/fetchers/browser.py). "chrome": bilgisayardaki Google Chrome;
    # boş: Playwright'ın kendi Chromium'u ("playwright install chromium" ile kurulur)
    browser_channel: str = "chrome"
    browser_sandbox: bool = True  # sadece konteynerde kapatılır (orada konteynerin kendisi ayırır)

    # Günlük veritabanı yedeği (app/services/backup.py). Göreli yol proje klasörüne göredir.
    backup_enabled: bool = True
    backup_dir: str = "yedekler"
    backup_keep_days: int = Field(default=30, ge=1)
    mysql_bin_dir: str = ""  # mysqldump PATH'te değilse MySQL'in bin klasörü

    @field_validator("check_times")
    @classmethod
    def _check_clock_times(cls, value: str) -> str:
        parse_clock_times(value)
        return value

    @field_validator("fx_time")
    @classmethod
    def _check_fx_time(cls, value: str) -> str:
        if len(parse_clock_times(value)) != 1:
            raise ValueError("FX_TIME tek bir saat olmalı (kur günde bir kez alınır).")
        return value

    @model_validator(mode="after")
    def _check_production_safety(self) -> "Settings":
        """Yayında eksik veya tehlikeli ayarla site hiç açılmaz; sebepler tek listede yazılır."""
        if self.is_development:
            return self
        site = urlsplit(self.site_url)
        problems = [text for wrong, text in (
            (not self.session_cookie_secure, "SESSION_COOKIE_SECURE=false sadece APP_ENV=development iken kullanılabilir."),
            (site.scheme != "https" or site.hostname in (None, "localhost", "127.0.0.1"),
             "SITE_URL sitenin https:// ile başlayan gerçek adresi olmalı."),
            (not self.client_ip_header,
             "CLIENT_IP_HEADER boş: bütün ziyaretçiler tek kişi sayılır ve site kendini kilitler (Railway için X-Real-IP)."),
            (not self.db_password.get_secret_value(), "DB_PASSWORD boş."),
            (self.db_user == "root", "DB_USER root olamaz; sadece bu veritabanına yetkili bir kullanıcı açın."),
            (not self.totp_encryption_key.get_secret_value(), "TOTP_ENCRYPTION_KEY boş: yönetim girişi çalışmaz."),
            (not self.contact_email, "CONTACT_EMAIL boş: fiyat kontrolleri yapılamaz."),
            (self.email_backend not in ("gmail", "resend"), "EMAIL_BACKEND gmail veya resend olmalı."),
        ) if wrong]
        if problems:
            raise ValueError("Yayın ayarları eksik:\n- " + "\n- ".join(problems))
        return self

    @property
    def is_development(self) -> bool:
        return self.app_env == "development"

    @property
    def allowed_host_list(self) -> list[str]:
        hosts = [h.strip().lower() for h in self.allowed_hosts.split(",") if h.strip()]
        return list(dict.fromkeys([*hosts, urlsplit(self.site_url).hostname or "localhost"]))

    @property
    def check_time_list(self) -> list[tuple[int, int]]:
        return parse_clock_times(self.check_times)

    @property
    def fx_time_value(self) -> tuple[int, int]:
        [value] = parse_clock_times(self.fx_time)
        return value

    @property
    def data_path(self) -> Path:
        return BASE_DIR / Path(self.data_dir).expanduser()

    @property
    def backup_path(self) -> Path:
        return self.data_path / Path(self.backup_dir).expanduser()

    def database_url(self, db_name: str | None = None) -> URL:
        # URL.create şifredeki özel karakterleri kendisi kaçışlar
        return URL.create(
            "mysql+pymysql",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=db_name or self.db_name,
            query={"charset": "utf8mb4"},
        )


def parse_clock_times(value: str) -> list[tuple[int, int]]:
    """'09:00, 19:00' → [(9, 0), (19, 0)]. Hatalı biçim, geçersiz veya tekrarlanan saat reddedilir."""
    times = []
    for part in value.split(","):
        match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", part.strip())
        if not match:
            raise ValueError(f"Saat SS:DD biçiminde olmalı (örnek 09:00): {part.strip()!r}")
        times.append((int(match[1]), int(match[2])))
    if len(set(times)) != len(times):
        raise ValueError(f"Aynı saat birden fazla yazılmış: {value!r}")
    return sorted(times)


@lru_cache
def get_settings() -> Settings:
    return Settings()
