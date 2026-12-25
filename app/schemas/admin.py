"""Admin paneli formlarının doğrulaması (Pydantic). Hata mesajları Türkçe."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, field_validator

from app.models.enums import Channel, CheckMode, Currency, Period, SourceType
from app.slugs import RESERVED_SLUGS

MAX_AMOUNT = Decimal("99999999.99")  # DECIMAL(10,2) sınırı
_AMOUNT_TEXT = re.compile(r"^\d+(\.\d+)?$")  # 1e3, NaN, -5 gibi biçimler kabul edilmez


def parse_amount(value) -> Decimal:
    """'1299.99', '1299,99', '1.299,99', '1.299,99 ₺' → Decimal('1299.99'). Float kullanılmaz."""
    if isinstance(value, Decimal):
        amount = value
    else:
        text = str(value).replace("₺", "").replace(" ", "").strip()
        if not text:
            raise ValueError("Tutar zorunlu.")
        if "," in text:
            text = text.replace(".", "").replace(",", ".")
        if not _AMOUNT_TEXT.match(text):
            raise ValueError("Tutar bir sayı olmalı (örnek: 1299,99).")
        try:
            amount = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError("Tutar bir sayı olmalı (örnek: 1299,99).") from exc
    if not amount.is_finite() or amount <= 0:
        raise ValueError("Tutar sıfırdan büyük olmalı.")
    if amount.as_tuple().exponent < -2:
        raise ValueError("Tutarda en fazla 2 ondalık olabilir.")
    if amount > MAX_AMOUNT:
        raise ValueError("Tutar çok büyük.")
    return amount.quantize(Decimal("0.01"))


def _blank_to_none(value):
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _checkbox(value) -> bool:
    return value in (True, "on", "1", "true")


Amount = Annotated[Decimal, BeforeValidator(parse_amount)]
OptionalText = Annotated[str | None, BeforeValidator(_blank_to_none)]
Checkbox = Annotated[bool, BeforeValidator(_checkbox)]
HttpsUrl = Annotated[str, BeforeValidator(_blank_to_none), Field(pattern=r"^https://[^\s<>\"']+$", max_length=500)]
OptionalHttpsUrl = Annotated[
    str | None, BeforeValidator(_blank_to_none), Field(pattern=r"^https://[^\s<>\"']+$", max_length=500)
]
Slug = Annotated[str, BeforeValidator(_blank_to_none), Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=64)]
Name = Annotated[str, BeforeValidator(_blank_to_none), Field(min_length=1, max_length=150)]
Note = Annotated[str | None, BeforeValidator(_blank_to_none), Field(max_length=2000)]
PublicNote = Annotated[str | None, BeforeValidator(_blank_to_none), Field(max_length=300)]

# Onay/düzeltmede seçilebilecek kaynak türleri (arşiv kaydı Adım 13'teki araçla girilir)
REVIEW_SOURCE_TYPES = (SourceType.OFFICIAL_PAGE, SourceType.APP_STORE, SourceType.OFFICIAL_ANNOUNCEMENT, SourceType.MANUAL)


class _Form(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class ApproveForm(_Form):
    """Kaynak linki veya geçerlilik tarihi eksik bekleyen kayıt onaylanırken doldurulur."""

    source_url: OptionalHttpsUrl = None
    source_type: SourceType = SourceType.OFFICIAL_PAGE
    effective_from: date | None = None  # tarih bilinmiyorsa boş (bkz. review.approve)
    # İşaretliyse girilen tarih kullanılmaz; fiyat yayınlanır ama tarihe bağlı bilgiler gösterilmez
    effective_date_unknown: bool = False

    @field_validator("effective_from", mode="before")
    @classmethod
    def _blank_date(cls, value):
        return value or None

    @field_validator("source_type")
    @classmethod
    def _source_type(cls, value: SourceType) -> SourceType:
        if value not in REVIEW_SOURCE_TYPES:
            raise ValueError("Geçersiz kaynak türü.")
        return value


class EffectiveDateForm(_Form):
    """Tarihi bilinmeyen onaylı fiyata sonradan gerçek geçerlilik tarihi girilir (Adım 13: Wayback)."""

    effective_from: date
    note: Note = None


class RejectForm(_Form):
    reason: Note = None


class PriceForm(_Form):
    """Düzeltme ve elle fiyat girişi: kaynak linki zorunlu."""

    amount: Amount
    effective_from: date
    source_url: HttpsUrl
    source_type: SourceType = SourceType.OFFICIAL_PAGE
    note: Note = None
    confirm_unusual: Checkbox = False  # bkz. review.UnusualChange

    @field_validator("source_type")
    @classmethod
    def _source_type(cls, value: SourceType) -> SourceType:
        if value not in REVIEW_SOURCE_TYPES:
            raise ValueError("Geçersiz kaynak türü.")
        return value


class ManualPriceForm(PriceForm):
    plan_id: int


# (zaman damgası, arşivlenen adres)
ARCHIVE_URL = re.compile(r"https://web\.archive\.org/web/(\d{14})/(https?://[^\s<>\"']+)")


class ArchivePriceForm(_Form):
    """Geçmiş fiyat: kaynağı Internet Archive'daki resmi sayfa kopyası olmak zorunda."""

    amount: Amount
    effective_from: date
    archive_url: Annotated[str, BeforeValidator(_blank_to_none), Field(max_length=500)]
    note: Note = None

    @field_validator("archive_url")
    @classmethod
    def _archive_url(cls, value: str) -> str:
        if not ARCHIVE_URL.fullmatch(value):
            raise ValueError("Listeden bir arşiv kopyası seçin (https://web.archive.org/web/... linki).")
        return value


class AnnouncementForm(_Form):
    plan_id: int
    new_amount: Amount
    effective_date: date
    source_url: HttpsUrl


class CategoryForm(_Form):
    name: Annotated[str, BeforeValidator(_blank_to_none), Field(min_length=1, max_length=100)]
    slug: Slug
    color: Annotated[str, BeforeValidator(_blank_to_none), Field(pattern=r"^#[0-9A-Fa-f]{6}$")]
    sort_order: int = 0


class ServiceForm(_Form):
    name: Name
    slug: Slug
    initials: Annotated[str, BeforeValidator(_blank_to_none), Field(min_length=1, max_length=4)]
    category_id: int
    extra_category_ids: list[int] = []
    official_url: OptionalHttpsUrl = None
    notes: Note = None
    is_active: Checkbox = False
    check_mode: CheckMode = CheckMode.AUTO

    @field_validator("slug")
    @classmethod
    def _not_reserved(cls, value: str) -> str:
        if value in RESERVED_SLUGS:
            raise ValueError("Bu adres sitenin kendi sayfalarına ayrılmış.")
        return value


class PlanForm(_Form):
    name: Name
    period: Period
    channel: Channel
    currency: Currency
    source_url: OptionalHttpsUrl = None
    public_note: PublicNote = None
    notes: Note = None
    sort_order: int = 0
    manual_check: Checkbox = False
    is_active: Checkbox = False


_MESSAGES = {
    "missing": "Bu alan zorunlu.",
    "string_type": "Bu alan zorunlu.",  # boş bırakılan metin alanı None olur
    "string_too_short": "Bu alan zorunlu.",
    "string_too_long": "Çok uzun.",
    "int_parsing": "Bir sayı girin.",
    "int_type": "Bir sayı girin.",
    "date_from_datetime_parsing": "Geçerli bir tarih girin.",
    "date_parsing": "Geçerli bir tarih girin.",
    "date_type": "Geçerli bir tarih girin.",
    "enum": "Geçersiz seçim.",
    "list_type": "Geçersiz seçim.",
}
_PATTERN_MESSAGES = {
    "source_url": "https:// ile başlayan geçerli bir adres girin.",
    "official_url": "https:// ile başlayan geçerli bir adres girin.",
    "slug": "Sadece küçük harf, rakam ve tire (ör. disney-plus).",
    "color": "Renk #RRGGBB biçiminde olmalı (ör. #F472B6).",
}


def form_errors(exc: ValidationError) -> dict[str, str]:
    """Pydantic hatalarını alan adı → Türkçe mesaj sözlüğüne çevirir."""
    errors: dict[str, str] = {}
    for err in exc.errors():
        field = str(err["loc"][0]) if err["loc"] else "_"
        if field in errors:
            continue
        kind = err["type"]
        if kind == "value_error":
            message = re.sub(r"^Value error, ", "", err["msg"])
        elif kind == "string_pattern_mismatch":
            message = _PATTERN_MESSAGES.get(field, "Geçersiz biçim.")
        else:
            message = _MESSAGES.get(kind, "Geçersiz değer.")
        errors[field] = message
    return errors
