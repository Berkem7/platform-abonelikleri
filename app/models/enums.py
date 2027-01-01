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


class ContactTopic(StrEnum):
    """"Bize ulaşın" formundaki konu listesi (sıra formdaki sıradır)."""

    WRONG_PRICE = "yanlis-fiyat"
    PRICE_RISE = "zam"
    MISSING_SERVICE = "eksik-abonelik"
    SITE_PROBLEM = "sorun"
    SUGGESTION = "oneri"
    OTHER = "diger"

    @property
    def label(self) -> str:
        return {
            ContactTopic.WRONG_PRICE: "Bir fiyat yanlış",
            ContactTopic.PRICE_RISE: "Zam geldi, sitede yok",
            ContactTopic.MISSING_SERVICE: "Aradığım abonelik sitede yok",
            ContactTopic.SITE_PROBLEM: "Sitede bir sorun var",
            ContactTopic.SUGGESTION: "Bir önerim var",
            ContactTopic.OTHER: "Başka bir konu",
        }[self]

    @property
    def is_price(self) -> bool:
        return self in (ContactTopic.WRONG_PRICE, ContactTopic.PRICE_RISE)


class AnnouncementStatus(StrEnum):
    ANNOUNCED = "announced"  # duyuruldu, henüz yürürlükte değil
    CONFIRMED = "confirmed"  # yürürlük tarihinde resmi sayfadan doğrulandı
    CANCELLED = "cancelled"
