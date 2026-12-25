"""seed.json dosyasının yapısı ve kuralları (Pydantic).

Dosya veritabanına yazılmadan önce tamamen doğrulanır; tek bir hata varsa
hiçbir şey yazılmaz.
"""

import re
from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.enums import Channel, Currency, Period
from app.slugs import RESERVED_SLUGS

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=64)]
HttpsUrl = Annotated[str, StringConstraints(pattern=r"^https://\S+$", max_length=500)]
Price = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]

_DATE_RE = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2}))?$")


class _Strict(BaseModel):
    # Yazım hatalı alan adları sessizce yok sayılmasın
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class SeedPlan(_Strict):
    name: Annotated[str, StringConstraints(min_length=1, max_length=150)]
    period: Period
    channel: Channel
    currency: Currency
    fiyat: Price | None
    dogrulandi: bool
    referans_kaynak: str | None = None
    referans_tarih: str | None = None
    not_: str | None = Field(default=None, alias="not")
    dipnot: Annotated[str, StringConstraints(max_length=300)] | None = None  # sitede paketin yanında yazar
    elle_bakilir: bool = False  # fiyatı giriş isteyen sayfada
    kaynak_url: HttpsUrl | None = None

    @model_validator(mode="after")
    def _check(self) -> "SeedPlan":
        if self.referans_tarih is not None:
            _ = self.effective_from  # biçimi kontrol eder, hatalıysa ValueError
        if self.dogrulandi and self.fiyat is not None and self.referans_tarih is None:
            raise ValueError(f"'{self.name}': doğrulanmış fiyatın referans_tarih alanı zorunlu")
        return self

    @property
    def effective_from(self) -> date | None:
        """'2026-12' → 2026-12-01, '2026-09-29' → 2026-09-29."""
        if self.referans_tarih is None:
            return None
        m = _DATE_RE.match(self.referans_tarih)
        if not m:
            raise ValueError(f"Geçersiz referans_tarih: {self.referans_tarih!r} (YYYY-AA veya YYYY-AA-GG)")
        year, month, day = m.groups()
        return date(int(year), int(month), int(day or 1))

    @property
    def key(self) -> tuple[str, Period, Channel]:
        return (self.name, self.period, self.channel)


class SeedService(_Strict):
    slug: Slug
    name: Annotated[str, StringConstraints(min_length=1, max_length=150)]
    initials: Annotated[str, StringConstraints(min_length=1, max_length=4)]
    official_url: HttpsUrl | None
    ek_kategoriler: list[Slug] = []
    paketler: list[SeedPlan]
    not_: str | None = Field(default=None, alias="not")

    @model_validator(mode="after")
    def _check(self) -> "SeedService":
        if self.slug in RESERVED_SLUGS:
            raise ValueError(f"'{self.slug}' sitenin kendi sayfalarına ayrılmış, servis slug'ı olamaz")
        dupes = [k for k, n in Counter(p.key for p in self.paketler).items() if n > 1]
        if dupes:
            raise ValueError(f"'{self.slug}': aynı paket birden fazla kez tanımlı: {dupes}")
        if self.official_url is None and any(p.dogrulandi and p.fiyat for p in self.paketler):
            raise ValueError(f"'{self.slug}': doğrulanmış fiyatı olan servisin official_url'i olmalı")
        return self


class SeedCategory(_Strict):
    slug: Slug
    name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    color: Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]
    servisler: list[SeedService]


class SeedFile(BaseModel):
    # _aciklama, _kurallar gibi açıklama alanları yok sayılır
    model_config = ConfigDict(extra="ignore")

    kategoriler: list[SeedCategory]

    @model_validator(mode="after")
    def _check(self) -> "SeedFile":
        cat_slugs = [c.slug for c in self.kategoriler]
        svc_slugs = [s.slug for c in self.kategoriler for s in c.servisler]
        for label, slugs in (("kategori", cat_slugs), ("servis", svc_slugs)):
            dupes = [s for s, n in Counter(slugs).items() if n > 1]
            if dupes:
                raise ValueError(f"Tekrarlanan {label} slug'ı: {dupes}")

        for cat in self.kategoriler:
            for svc in cat.servisler:
                for extra in svc.ek_kategoriler:
                    if extra not in cat_slugs:
                        raise ValueError(f"'{svc.slug}': bilinmeyen ek kategori '{extra}'")
                    if extra == cat.slug:
                        raise ValueError(f"'{svc.slug}': ek kategori ana kategoriyle aynı olamaz")
        return self
