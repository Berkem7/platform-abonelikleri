"""Jinja2 kurulumu ve Türkçe biçim yardımcıları."""

from datetime import date, datetime
from decimal import Decimal

from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader, StrictUndefined, pass_context

from app.config import BASE_DIR, get_settings
from app.extras import split_extras
from app.logos import logo_url
from app.models.enums import Channel, Currency, Period
from app.timeutil import MONTHS_FULL, now_istanbul, to_istanbul

MONTHS = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]

PERIOD_SUFFIX = {Period.MONTHLY: "/ay", Period.YEARLY: "/yıl"}
PERIOD_LABEL = {Period.MONTHLY: "Aylık", Period.YEARLY: "Yıllık"}
CHANNEL_LABEL = {Channel.WEB: "Web", Channel.APP_STORE: "App Store", Channel.GOOGLE_PLAY: "Google Play"}


def _tr_number(value: Decimal, decimals: int) -> str:
    # 1,299.99 → 1.299,99
    text = f"{value:,.{decimals}f}"
    return text.replace(",", "\0").replace(".", ",").replace("\0", ".")


def format_money(amount: Decimal, currency: Currency | str) -> str:
    """Türk formatı: 1.299,99 ₺ / $19,99"""
    number = _tr_number(Decimal(amount), 2)
    return f"${number}" if currency == Currency.USD else f"{number} ₺"


def format_pct(value: Decimal) -> str:
    """+%12,5 / -%3,0 / %0,0"""
    sign = "+" if value > 0 else "-" if value < 0 else ""
    return f"{sign}%{_tr_number(abs(value), 1)}"


def format_date(day: date) -> str:
    """29 Eyl 2026"""
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def format_month_year(day: date) -> str:
    """Aralık 2026"""
    return f"{MONTHS_FULL[day.month - 1]} {day.year}"


def format_check_time(dt: datetime, now: datetime | None = None) -> str:
    """UTC zamanı İstanbul saatiyle: 'bugün 09:00', 'dün 19:00' veya '3 Ara 2026 09:00'."""
    local = to_istanbul(dt)
    today = (to_istanbul(now) if now else now_istanbul()).date()
    clock = local.strftime("%H:%M")
    days = (today - local.date()).days
    if days == 0:
        return f"bugün {clock}"
    if days == 1:
        return f"dün {clock}"
    return f"{format_date(local.date())} {clock}"


def format_check_day(dt: datetime, now: datetime | None = None) -> str:
    """Ziyaretçiye saat gösterilmez: '2 Aralık', geçen yıllar için '2 Aralık 2025'."""
    day = to_istanbul(dt).date()
    this_year = (to_istanbul(now) if now else now_istanbul()).year
    text = f"{day.day} {MONTHS_FULL[day.month - 1]}"
    return text if day.year == this_year else f"{text} {day.year}"


STATIC_DIR = BASE_DIR / "app" / "static"


@pass_context
def url_for(context, name: str, /, **path_params) -> str:
    """Sadece yol döndürür (/kategori/muzik). Tam adres, isteğin Host başlığına bağlı olurdu."""
    path = context["request"].url_for(name, **path_params).path
    if name == "static" and path.endswith((".css", ".js")):
        # Dosya değişince adresi de değişir: tarayıcı güncellemeden sonra sakladığı eski dosyayı kullanmaz
        path += f"?v={(STATIC_DIR / path_params['path'].lstrip('/')).stat().st_mtime_ns // 1_000_000:x}"
    return path


def _make_env() -> Environment:
    env = Environment(
        loader=FileSystemLoader(BASE_DIR / "app" / "templates"),
        autoescape=True,  # kapatılmaz; |safe kullanılmaz
        undefined=StrictUndefined,  # şablondaki yazım hataları sessizce boş geçmesin
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters.update(
        money=format_money,
        pct=format_pct,
        tarih=format_date,
        ay_yil=format_month_year,
        kur=lambda rate: _tr_number(rate, 4),
        kontrol_zamani=format_check_time,
        kontrol_gunu=format_check_day,
        donem=lambda period: PERIOD_SUFFIX[period],
        donem_adi=lambda period: PERIOD_LABEL[period],
        kanal=lambda channel: CHANNEL_LABEL[channel],
        ekler=split_extras,
    )
    env.globals.update(
        url_for=url_for,  # Starlette'in tam adres üreten url_for'unun yerine
        logo_url=logo_url,
        site_name=get_settings().site_name,
        site_url=get_settings().site_url.rstrip("/"),
    )
    return env


templates = Jinja2Templates(env=_make_env())
