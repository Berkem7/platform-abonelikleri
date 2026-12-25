"""/aboneliklerim: ziyaretçinin kendi paketlerini seçip toplamını gördüğü sayfanın verisi.

Seçim sadece ziyaretçinin tarayıcısında durur, sunucuya gönderilmez. Bu yüzden toplam tarayıcıda hesaplanır;
yuvarlama hatası olmasın diye tutarlar kuruş/sent olarak tam sayı verilir. Onaylı fiyatı olmayan paket listelenmez.
"""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Category, FxRate, Service
from app.models.enums import Channel
from app.services.popularity import overall_key
from app.services.pricing import PlanPrices, ServiceSummary
from app.text import search_fold


def minor_units(amount: Decimal) -> int:
    """60,00 ₺ → 6000 kuruş."""
    return int(amount * 100)


@dataclass(frozen=True)
class PlanOption:
    prices: PlanPrices

    @property
    def minor(self) -> int:
        return minor_units(self.prices.current.amount)


@dataclass(frozen=True)
class ServiceOption:
    service: Service
    plans: list[PlanOption]

    @property
    def show_channel(self) -> bool:
        """Aynı paket hem webde hem mağazada varsa hangisi olduğu yazılır; sadece webdeyse gerek yok."""
        return any(p.prices.plan.channel != Channel.WEB for p in self.plans)

    @property
    def search_text(self) -> str:
        return f"{search_fold(self.service.name)} {self.service.slug.replace('-', ' ')} {search_fold(self.service.category.name)}"


@dataclass(frozen=True)
class CategoryOptions:
    category: Category
    services: list[ServiceOption]


def subscription_options(summaries: list[ServiceSummary]) -> list[CategoryOptions]:
    """Kategori sırasıyla servisler ve fiyatı bilinen paketleri. Servis sadece ana kategorisinde bir kez geçer."""
    groups: dict[int, CategoryOptions] = {}
    for summary in sorted(summaries, key=lambda s: overall_key(s.service)):
        plans = [PlanOption(p) for p in summary.plans if p.current is not None]
        if not plans:
            continue
        category = summary.service.category
        groups.setdefault(category.id, CategoryOptions(category, [])).services.append(ServiceOption(summary.service, plans))
    return sorted(groups.values(), key=lambda g: (g.category.sort_order, g.category.id))


def latest_fx_rate(db: Session) -> FxRate | None:
    """TCMB'den alınan son USD/TRY kuru; hiç alınmadıysa None (dolar toplamı ayrı gösterilir)."""
    return db.scalars(select(FxRate).order_by(FxRate.date.desc()).limit(1)).first()
