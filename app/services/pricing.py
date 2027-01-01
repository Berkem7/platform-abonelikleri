"""Fiyat hesapları.

Sadece onaylı (approved) ve geçerlilik tarihi gelmiş fiyat kayıtları kullanılır.
Bekleyen ve reddedilen kayıtlar bu modüle hiç yüklenmez. Hesaplanan değerler
(son zam, 1 yıllık değişim, son değişim) her seferinde price_points'ten bulunur.

Geçerlilik tarihi bilinmeyen (effective_date_unknown) fiyat: sıralamada görüldüğü gün
kullanılır, böylece güncel fiyat olarak görünür. Gerçek başlangıcı o günden önce de olabilir;
bu yüzden ona bağlı tarih, zam ve 1 yıllık değişim gösterilmez, grafiğe girmez.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import Announcement, Category, CheckRun, Plan, PricePoint, Service
from app.models.enums import AnnouncementStatus, Channel, CheckResult, Currency, Period, PriceStatus
from app.services.popularity import overall_key
from app.templating import CHANNEL_LABEL, PERIOD_LABEL, format_date, format_money, format_month_year
from app.text import turkish_sort_key
from app.timeutil import one_year_before, to_istanbul, today_istanbul


FIRST_SEEN_MIN_AGE = timedelta(days=45)


def effective_date(point: PricePoint) -> date:
    """Fiyatın geçerli olduğu gün; tarih girilmemişse görüldüğü gün (İstanbul)."""
    return point.effective_from or to_istanbul(point.observed_at).date()


def date_known(point: PricePoint) -> bool:
    return not point.effective_date_unknown


def change_label(point: PricePoint) -> str | None:
    """Fiyatın ne zaman değiştiği, bilindiği kadarıyla: "3 Eki 2026" veya "Aralık 2026".

    Tam gün bilinmiyorsa değişim, eski fiyatın son görüldüğü günle yeninin ilk görüldüğü gün arasındadır;
    tek ay yazılır: yeni fiyatın ilk görüldüğü ay.
    Eski fiyat hiç görülmediyse değişim tarihi bilinmez: None (görüldüğü gün zam günü gibi yazılmaz).
    """
    end = effective_date(point)
    if date_known(point) and not point.date_is_latest:
        return format_date(end)
    start = point.old_price_seen_on
    return format_month_year(end) if start and start <= end else None


def timing_label(point: PricePoint, today: date | None = None) -> str | None:
    """Tablolarda "En son fiyat tarihi": son değişimin tarihi; fiyat hiç değişmediyse bilinen en eski ayı ("Ocak 2025").

    Hiç değişmemiş fiyatı ilk kez yakın zamanda gördüysek None: içinde bulunulan ay yeni zam gibi okunur.
    """
    if text := change_label(point):
        return text
    first_seen = effective_date(point)
    return format_month_year(first_seen) if (today or today_istanbul()) - first_seen >= FIRST_SEEN_MIN_AGE else None


def seen_label(point: PricePoint) -> str:
    """Fiyat geçmişi satırı: değişim tarihi bilinmiyorsa fiyatın görüldüğü ay."""
    return change_label(point) or f"görüldü: {format_month_year(effective_date(point))}"


def percent_change(old: Decimal, new: Decimal) -> Decimal:
    return ((new - old) / old * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Increase:
    """Bir paketin onaylı fiyatının bir öncekinden yüksek olması (zam)."""

    plan: Plan
    old: PricePoint
    new: PricePoint

    @property
    def date(self) -> date:
        return effective_date(self.new)

    @property
    def pct(self) -> Decimal:
        return percent_change(self.old.amount, self.new.amount)

    @property
    def sure_date(self) -> date:
        """Sıralama için: günü bilinmeyen zam, olabileceği en erken güne göre sıralanır (en yeniymiş gibi öne geçmez)."""
        return (self.new.old_price_seen_on or self.date) if self.new.date_is_latest else self.date


@dataclass
class PlanPrices:
    plan: Plan
    # Onaylı ve bugün itibarıyla geçerli kayıtlar, eskiden yeniye
    history: list[PricePoint] = field(default_factory=list)

    @property
    def is_addon(self) -> bool:
        """Tek başına alınamayan eklenti (ör. Reklamsız Prime Video): "en ucuz paket" sayılmaz."""
        return "eklentisi" in self.plan.name.lower()

    @property
    def current(self) -> PricePoint | None:
        return self.history[-1] if self.history else None

    @property
    def current_since(self) -> date | None:
        """Güncel fiyatın geçerlilik tarihi (paketin son değişimi); bilinmiyorsa None."""
        current = self.current
        return effective_date(current) if current and date_known(current) else None

    def price_on(self, day: date) -> PricePoint | None:
        found = None
        for point in self.history:
            if effective_date(point) <= day:
                found = point
        return found

    @property
    def previous(self) -> PricePoint | None:
        """Güncel fiyattan önceki, tutarı farklı olan son onaylı fiyat (aynı para birimi)."""
        current = self.current
        if current is None:
            return None
        for point in reversed(self.history[:-1]):
            if point.currency == current.currency and point.amount != current.amount:
                return point
        return None

    @property
    def increases(self) -> list[Increase]:
        """Zamlar; tarihi bilinmeyen yeni fiyatın zammı tarihsiz olacağı için listelenmez."""
        return [
            Increase(self.plan, old, new)
            for old, new in zip(self.history, self.history[1:])
            if old.currency == new.currency and new.amount > old.amount and date_known(new)
        ]

    def dates_reliable_after(self, day: date) -> bool:
        """day'den sonra tarihi bilinmeyen bir fiyat yoksa geçmiş bu aralıkta güvenilirdir.

        Tarihi bilinmeyen fiyatın gerçek başlangıcı görüldüğü günden sonra olamaz; görüldüğü
        gün day'den önceyse day'deki fiyatı yanlış göstermez. Tam günü bilinmeyen fiyatta
        eski fiyatın day'de veya sonrasında hâlâ görülmüş olması gerekir.
        """
        return all(
            effective_date(p) <= day
            or (date_known(p) and not p.date_is_latest)
            or (p.old_price_seen_on is not None and p.old_price_seen_on >= day)
            for p in self.history
        )

    @property
    def last_increase(self) -> Increase | None:
        """Tarihi bilinen son zam. Ondan sonra tarihi bilinmeyen bir değişim varsa artık "son" değildir: None."""
        increases = self.increases
        if not increases or self.undated_increase is not None:
            return None
        return increases[-1]

    @property
    def last_pct(self) -> Decimal | None:
        """Önceki fiyattan güncel fiyata değişim oranı (zam artı, indirim eksi); önceki fiyat bilinmiyorsa None."""
        if self.current is None or self.previous is None:
            return None
        return percent_change(self.previous.amount, self.current.amount)

    @property
    def undated_increase(self) -> Decimal | None:
        """Güncel fiyata geçişin oranı, tarihi bilinmiyorsa (sitede ay aralığı veya "tarihi bilinmiyor" yazar)."""
        if self.current is None or date_known(self.current) or self.previous is None or self.previous.amount >= self.current.amount:
            return None
        return percent_change(self.previous.amount, self.current.amount)


@dataclass
class ServiceSummary:
    service: Service
    plans: list[PlanPrices]
    today: date

    @property
    def headline(self) -> PlanPrices | None:
        """Kartta gösterilen paket: en ucuz aylık (TL öncelikli); aylık yoksa en ucuz yıllık."""
        priced = [p for p in self.plans if p.current is not None and not p.is_addon]
        monthly = [p for p in priced if p.plan.period == Period.MONTHLY]
        candidates = monthly or priced
        if not candidates:
            return None
        return min(
            candidates,
            key=lambda p: (p.current.currency != Currency.TRY, p.current.amount, p.plan.sort_order),
        )

    def cheapest_monthly(self, usd_try: Decimal | None) -> PlanPrices | None:
        """"En ucuz aylık" etiketi alan paket; dolar fiyatı TCMB kuruyla karşılaştırılır.

        Karşılaştıracak başka aylık paket, tek bir en ucuz veya gereken kur yoksa None.
        """
        monthly = [
            p for p in self.plans
            if p.current is not None and not p.is_addon and p.plan.period == Period.MONTHLY
        ]
        if len({p.current.currency for p in monthly}) > 1 and usd_try is None:
            return None
        rates = {Currency.TRY: Decimal(1), Currency.USD: usd_try or Decimal(1)}
        ranked = sorted((p.current.amount * rates[p.current.currency], i) for i, p in enumerate(monthly))
        if len(ranked) < 2 or ranked[0][0] == ranked[1][0]:
            return None
        return monthly[ranked[0][1]]

    @property
    def last_change(self) -> date | None:
        """Kartta gösterilen fiyatın geçerlilik tarihi."""
        headline = self.headline
        return headline.current_since if headline else None

    @property
    def latest_change(self) -> date | None:
        point = self.latest_point
        return effective_date(point) if point else None

    @property
    def latest_point(self) -> PricePoint | None:
        """Servis sayfası: güncel fiyatlardan değiştiği tarih bilinenlerin en yenisi."""
        currents = [p.current for p in self.plans if p.current is not None and change_label(p.current)]
        return max(currents, key=lambda c: (effective_date(c), date_known(c)), default=None)

    @property
    def timing_text(self) -> str | None:
        """Servis sayfasındaki "En son fiyat tarihi": en yeni değişim, hiçbiri değişmediyse karttaki fiyatın tarihi."""
        point = self.latest_point or (self.headline.current if self.headline else None)
        return timing_label(point) if point else None

    @property
    def yearly_change(self) -> Decimal | None:
        """Kartta gösterilen paketin 1 yıl önceki onaylı fiyatına göre değişimi (%)."""
        headline = self.headline
        if headline is None:
            return None
        year_ago = one_year_before(self.today)
        if not headline.dates_reliable_after(year_ago):
            return None
        base = headline.price_on(year_ago)
        current = headline.current
        if base is None or base.currency != current.currency:
            return None
        return percent_change(base.amount, current.amount)

    @property
    def last_increase(self) -> Increase | None:
        increases = [p.last_increase for p in self.plans if p.last_increase is not None]
        if not increases:
            return None
        return max(increases, key=lambda i: (i.date, i.pct))

    @property
    def monthly_equivalent(self) -> Decimal | None:
        """Sadece sıralama için: yıllık fiyat / 12."""
        headline = self.headline
        if headline is None:
            return None
        amount = headline.current.amount
        return amount / 12 if headline.plan.period == Period.YEARLY else amount


class SortMode(StrEnum):
    POPULAR = "populer"
    LAST_INCREASE = "son-zam"
    CHEAPEST = "en-ucuz"
    YEARLY_INCREASE = "yillik-artis"

    @property
    def label(self) -> str:
        return {
            SortMode.POPULAR: "En popüler",
            SortMode.LAST_INCREASE: "En son zam",
            SortMode.CHEAPEST: "En ucuz",
            SortMode.YEARLY_INCREASE: "1 yılda en çok artan",
        }[self]

    @classmethod
    def parse(cls, value: str | None) -> "SortMode":
        try:
            return cls(value)
        except ValueError:
            return cls.POPULAR


def sort_summaries(summaries: list[ServiceSummary], mode: SortMode) -> list[ServiceSummary]:
    """Değeri olmayan servisler sona gider; eşitlikte popülerlik sırası."""
    by_popularity = sorted(summaries, key=lambda s: overall_key(s.service))

    if mode == SortMode.POPULAR:
        return by_popularity
    if mode == SortMode.CHEAPEST:
        with_value = [s for s in by_popularity if s.headline is not None]
        with_value.sort(key=lambda s: (s.headline.current.currency != Currency.TRY, s.monthly_equivalent))
    elif mode == SortMode.YEARLY_INCREASE:
        with_value = [s for s in by_popularity if s.yearly_change is not None]
        with_value.sort(key=lambda s: s.yearly_change, reverse=True)
    else:
        with_value = [s for s in by_popularity if s.last_increase is not None]
        with_value.sort(key=lambda s: s.last_increase.sure_date, reverse=True)

    included = {id(s) for s in with_value}
    return with_value + [s for s in by_popularity if id(s) not in included]


def latest_increases(summaries: list[ServiceSummary], limit: int = 3) -> list[ServiceSummary]:
    """En son zam alan servisler (servis başına bir zam), en yeni önce."""
    with_increase = [s for s in summaries if s.last_increase is not None]
    with_increase.sort(key=lambda s: (s.last_increase.sure_date, s.last_increase.pct), reverse=True)
    return with_increase[:limit]


def load_summaries(
    db: Session, today: date, *, category_id: int | None = None, slug: str | None = None
) -> list[ServiceSummary]:
    """Aktif servislerin özetleri. Sadece approved ve geçerlilik tarihi gelmiş fiyatlar yüklenir.

    category_id verilirse o kategorideki (ek kategori dahil), slug verilirse tek servis.
    """
    query = (
        select(Service)
        .where(Service.is_active.is_(True))
        .options(
            selectinload(Service.category),
            selectinload(Service.extra_categories),
            selectinload(Service.plans),
        )
    )
    if category_id is not None:
        query = query.where(
            (Service.category_id == category_id)
            | Service.extra_categories.any(Category.id == category_id)
        )
    if slug is not None:
        query = query.where(Service.slug == slug)
    services = db.scalars(query).all()
    if not services:
        return []

    points = db.scalars(
        select(PricePoint)
        .join(Plan)
        .where(
            PricePoint.status == PriceStatus.APPROVED,
            Plan.is_active.is_(True),
            Plan.service_id.in_([s.id for s in services]),
        )
    ).all()

    by_plan: dict[int, list[PricePoint]] = defaultdict(list)
    for point in points:
        if effective_date(point) <= today:  # ileri tarihli onaylı fiyat henüz geçerli değil
            by_plan[point.plan_id].append(point)

    summaries = []
    for service in services:
        plans = []
        for plan in sorted(service.plans, key=lambda p: (p.sort_order, p.id)):
            if not plan.is_active:
                continue
            history = sorted(by_plan[plan.id], key=lambda p: (effective_date(p), p.observed_at, p.id))
            plans.append(PlanPrices(plan=plan, history=history))
        summaries.append(ServiceSummary(service=service, plans=plans, today=today))
    return summaries


@dataclass(frozen=True)
class CategoryCount:
    category: Category
    count: int


def category_counts(db: Session) -> list[CategoryCount]:
    """Kategoriler ve içindeki aktif servis sayısı (ek kategoriler dahil)."""
    services = db.scalars(
        select(Service)
        .where(Service.is_active.is_(True))
        .options(selectinload(Service.extra_categories))
    ).all()
    counts: dict[int, int] = defaultdict(int)
    for service in services:
        for cat_id in {service.category_id, *(c.id for c in service.extra_categories)}:
            counts[cat_id] += 1
    categories = db.scalars(select(Category).order_by(Category.sort_order, Category.id)).all()
    return [CategoryCount(c, counts[c.id]) for c in categories]


COPY_READ = "Resmi sayfanın arşiv kopyası okundu:"  # check_runs.message satırı: "<bu> <adres> — 14 Aralık 2026"


def last_copy_day(db: Session, service_id: int) -> str | None:
    """Son başarılı kontrol, sayfanın arşiv kopyasını okuduysa kopyanın günü ("14 Aralık 2026")."""
    message = db.scalar(
        select(CheckRun.message)
        .where(CheckRun.service_id == service_id, CheckRun.result.is_not(None), CheckRun.result != CheckResult.FAILED)
        .order_by(CheckRun.id.desc()).limit(1)
    )
    return next((line.rsplit(" — ", 1)[1] for line in (message or "").splitlines() if line.startswith(COPY_READ)), None)


def last_check_time(db: Session, service_id: int | None = None) -> datetime | None:
    """En son başarılı resmi sayfa kontrolünün zamanı (tüm servisler veya tek servis).

    Başarısız kontroller sayılmaz: sayfa okunamadıysa "Son kontrol: bugün" yanlış güven verir.
    """
    query = select(func.max(CheckRun.finished_at)).where(
        CheckRun.result.is_not(None), CheckRun.result != CheckResult.FAILED
    )
    if service_id is not None:
        query = query.where(CheckRun.service_id == service_id)
    return db.scalar(query)


def active_announcements(db: Session, service_id: int, today: date) -> list[Announcement]:
    """Servisin henüz yürürlüğe girmemiş, duyurulmuş zamları (en yakın tarih önce)."""
    return list(
        db.scalars(
            select(Announcement)
            .join(Plan)
            .where(
                Plan.service_id == service_id,
                Plan.is_active.is_(True),
                Announcement.status == AnnouncementStatus.ANNOUNCED,
                Announcement.effective_date >= today,
            )
            .options(selectinload(Announcement.plan))
            .order_by(Announcement.effective_date, Announcement.id)
        )
    )


def chart_series(summary: ServiceSummary, today: date) -> list[dict]:
    """Grafik verisi: her paket için onaylı fiyat geçmişi.

    Tutarlar JSON'a metin olarak yazılır (float'a çevrilmez); tarayıcı çizim için sayıya çevirir.
    Son fiyat bugüne kadar uzatılır ki basamak çizgisi bugünde bitsin.
    """
    series = []
    for plan_prices in summary.plans:
        if not plan_prices.history:
            continue
        plan = plan_prices.plan
        points = [
            {"d": effective_date(p).isoformat(), "v": str(p.amount), "t": format_money(p.amount, p.currency), "w": seen_label(p)}
            for p in plan_prices.history
            if date_known(p)  # tarihi bilinmeyen fiyat yanlış tarihte çizilmesin
        ]
        if not points:
            continue
        # Güncel fiyatın tarihi bilinmiyorsa eski fiyat bugüne uzatılmaz (güncelmiş gibi görünmesin)
        if date_known(plan_prices.current) and points[-1]["d"] < today.isoformat():
            points.append({**points[-1], "d": today.isoformat(), "w": format_date(today)})
        channel = f" · {CHANNEL_LABEL[plan.channel]}" if plan.channel != Channel.WEB else ""
        label = f"{plan.name} · {PERIOD_LABEL[plan.period]}{channel}"
        series.append({"id": plan.id, "label": label, "name": plan.name + channel, "period": plan.period, "points": points})
    return series
