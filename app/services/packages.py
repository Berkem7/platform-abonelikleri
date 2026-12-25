"""Servis sayfasındaki paket kutuları: aynı adlı paketin aylık/yıllık ve App Store/Web fiyatları tek kutuda durur."""

from dataclasses import dataclass

from app.models.enums import Period
from app.services.pricing import PlanPrices

ROW_UNITS = 6  # geniş ekranda bir satıra en çok kaç fiyat kartı sığar


@dataclass(frozen=True)
class Package:
    name: str
    offers: list[PlanPrices]

    @property
    def is_addon(self) -> bool:
        return self.offers[0].is_addon

    @property
    def note(self) -> str | None:
        """Pakete dahil olanlar (app/extras.py)."""
        return next((o.plan.public_note for o in self.offers if o.plan.public_note), None)


def group_packages(plans: list[PlanPrices]) -> list[Package]:
    """Paketler ilk göründükleri sırayla; kutunun içinde aynı kanalın aylığı ve yıllığı yan yana."""
    channels = list(dict.fromkeys(p.plan.channel for p in plans))  # bütün kutularda aynı sıra
    by_name: dict[str, list[PlanPrices]] = {}
    for plan_prices in plans:
        by_name.setdefault(plan_prices.plan.name, []).append(plan_prices)
    packages = []
    for name, offers in by_name.items():
        offers.sort(key=lambda o: (channels.index(o.plan.channel), o.plan.period != Period.MONTHLY))
        packages.append(Package(name, offers))
    return packages


def package_rows(packages: list[Package]) -> list[list[Package]]:
    """Kutuları, sırayı bozmadan satırlara dengeli böler: son satırda tek başına kalan geniş kutu olmasın."""
    left = sum(len(p.offers) for p in packages)
    rows_left = -(-left // ROW_UNITS)
    rows: list[list[Package]] = []
    row: list[Package] = []
    used = 0
    for package in packages:
        size = len(package.offers)
        target = left / max(rows_left, 1)
        # Kutu eklenince hedeften, eklenmeden kalmaktan daha çok uzaklaşılıyorsa yeni satır
        if row and (used + size > ROW_UNITS or (rows_left > 1 and abs(used + size - target) > abs(used - target))):
            rows.append(row)
            left, rows_left = left - used, rows_left - 1
            row, used = [], 0
        row.append(package)
        used += size
    return rows + [row] if row else rows
