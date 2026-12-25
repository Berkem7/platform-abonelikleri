"""Veritabanındaki sabit değer listeleri."""

from enum import StrEnum


class Period(StrEnum):
    MONTHLY = "monthly"
    YEARLY = "yearly"


class Channel(StrEnum):
    WEB = "web"
    APP_STORE = "app_store"
    GOOGLE_PLAY = "google_play"


class Currency(StrEnum):
    TRY = "TRY"
    USD = "USD"


class CheckMode(StrEnum):
    AUTO = "auto"  # okuyucu ile otomatik kontrol
    MANUAL = "manual"  # sayfa okunamıyor/engelliyor: elle kontrol


class PriceStatus(StrEnum):
    APPROVED = "approved"
    PENDING = "pending"
    REJECTED = "rejected"


class SourceType(StrEnum):
    OFFICIAL_PAGE = "official_page"
    APP_STORE = "app_store"
    ARCHIVE = "archive"
    OFFICIAL_ANNOUNCEMENT = "official_announcement"
    MANUAL = "manual"


class CheckTrigger(StrEnum):
    SCHEDULE = "schedule"
    EARLY_WARNING = "early_warning"
    USER_REPORT = "user_report"
    MANUAL = "manual"


class CheckResult(StrEnum):
    UNCHANGED = "unchanged"
    CHANGED = "changed"
    FAILED = "failed"
    SUSPICIOUS = "suspicious"


class AnnouncementStatus(StrEnum):
    ANNOUNCED = "announced"  # duyuruldu, henüz yürürlükte değil
    CONFIRMED = "confirmed"  # yürürlük tarihinde resmi sayfadan doğrulandı
    CANCELLED = "cancelled"
