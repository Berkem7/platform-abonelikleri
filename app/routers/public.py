"""Herkese açık sayfalar.

/{servis_slug} kök adreste olduğu için bu router uygulamaya en son eklenir.
"""

import re
from enum import StrEnum
from html import escape
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Category
from app.models.enums import Channel, Currency
from app.services.compare import MAX_SERVICES, build_rows, count_wins, parse_selection, suggested_groups
from app.services.increases import IncreasePeriod, list_increases, paginate
from app.services.my_subscriptions import latest_fx_rate, subscription_options
from app.services.packages import group_packages, package_rows
from app.services.popularity import category_key, overall_key
from app.services.search import MAX_QUERY_LENGTH, active_services, search_services
from app.services.pricing import (
    SortMode,
    active_announcements,
    category_counts,
    change_label,
    chart_series,
    last_check_time,
    last_copy_day,
    latest_increases,
    load_summaries,
    seen_label,
    sort_summaries,
    timing_label,
)
from app.slugs import RESERVED_SLUGS
from app.templating import PERIOD_SUFFIX, format_money, templates
from app.timeutil import today_istanbul

router = APIRouter()

# templating.py pricing'i içe aktaramaz (döngüsel bağımlılık); filtre burada eklenir
templates.env.filters["degisim"] = change_label
templates.env.filters["zamanlama"] = timing_label
templates.env.filters["kayit_tarihi"] = seen_label

_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class ChannelFilter(StrEnum):
    WEB = "web"
    APP_STORE = "app-store"
    GOOGLE_PLAY = "google-play"

    @property
    def channel(self) -> Channel:
        return {
            ChannelFilter.WEB: Channel.WEB,
            ChannelFilter.APP_STORE: Channel.APP_STORE,
            ChannelFilter.GOOGLE_PLAY: Channel.GOOGLE_PLAY,
        }[self]

    @property
    def label(self) -> str:
        return {
            ChannelFilter.WEB: "Web",
            ChannelFilter.APP_STORE: "App Store",
            ChannelFilter.GOOGLE_PLAY: "Google Play",
        }[self]

    @classmethod
    def parse(cls, value: str | None) -> "ChannelFilter | None":
        try:
            return cls(value)
        except ValueError:
            return None  # geçersiz veya boş: tüm kanallar


@router.get("/", response_class=HTMLResponse)
def home(request: Request, sirala: str | None = None, db: Session = Depends(get_db)):
    sort_mode = SortMode.parse(sirala)
    summaries = load_summaries(db, today_istanbul())
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "summaries": sort_summaries(summaries, sort_mode),
            "popular": sorted((s.service for s in summaries), key=overall_key)[:6],
            "latest": latest_increases(summaries),
            "categories": category_counts(db),
            "active_category": None,
            "last_check": last_check_time(db),
            "sort_mode": sort_mode,
            "sort_modes": list(SortMode),
        },
    )


@router.get("/renkler.css")
def category_colors(db: Session = Depends(get_db)) -> Response:
    """Kategori renkleri CSS sınıfı olarak; satır içi style kullanmamak için (CSP)."""
    lines = [
        f".cat-{c.id}{{--dot:{c.color}}}"
        for c in db.scalars(select(Category).order_by(Category.id))
        if _HEX_COLOR.match(c.color)  # geçersiz renk CSS'e hiç yazılmaz
    ]
    return Response(
        "\n".join(lines) + "\n",
        media_type="text/css; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/yontem", response_class=HTMLResponse)
def method_page(request: Request):
    return templates.TemplateResponse(
        request, "method.html", {"check_times": [f"{h:02d}.{m:02d}" for h, m in get_settings().check_time_list]}
    )


@router.get("/robots.txt")
def robots_txt() -> Response:
    lines = ["User-agent: *", *(f"Disallow: {path}" for path in ("/yonetim", "/api/", "/ara", "/alarm/")),
             "", f"Sitemap: {get_settings().site_url.rstrip('/')}/sitemap.xml"]
    return Response("\n".join(lines) + "\n", media_type="text/plain; charset=utf-8")


@router.get("/sitemap.xml")
def sitemap(request: Request, db: Session = Depends(get_db)) -> Response:
    """Herkese açık bütün sayfalar; servislerde bilinen son fiyat değişikliği tarihi."""
    site = get_settings().site_url.rstrip("/")
    pages: list[tuple[str, str | None]] = [
        (request.url_for(name).path, None)
        for name in ("home", "my_subscriptions_page", "increases_page", "compare_page", "alert_page", "contact_page", "report_page", "missing_page", "method_page", "privacy_page")
    ]
    pages += [(f"/kategori/{c.category.slug}", None) for c in category_counts(db)]
    for summary in sorted(load_summaries(db, today_istanbul()), key=lambda s: s.service.slug):
        changed = summary.latest_change
        pages.append((f"/{summary.service.slug}", changed.isoformat() if changed else None))
    body = "".join(
        f"  <url><loc>{escape(site + path)}</loc>{f'<lastmod>{day}</lastmod>' if day else ''}</url>\n" for path, day in pages
    )
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{body}</urlset>\n'
    return Response(xml, media_type="application/xml; charset=utf-8")


@router.get("/kategori/{slug}", response_class=HTMLResponse)
def category_page(request: Request, slug: str, kanal: str | None = None, db: Session = Depends(get_db)):
    category = db.scalars(select(Category).where(Category.slug == slug)).one_or_none()
    if category is None:
        raise HTTPException(status_code=404)

    channel_filter = ChannelFilter.parse(kanal)
    summaries = sorted(
        load_summaries(db, today_istanbul(), category_id=category.id),
        key=lambda s: category_key(s.service, category.slug),
    )
    groups = []
    for s in summaries:
        plans = [p for p in s.plans if channel_filter is None or p.plan.channel == channel_filter.channel]
        if plans:
            groups.append((s, plans))
        elif not s.plans and channel_filter is None:
            groups.append((s, [None]))  # paketi henüz tanımlanmamış servis de listede görünsün
    fx = latest_fx_rate(db)
    return templates.TemplateResponse(
        request,
        "category.html",
        {
            "category": category,
            "categories": category_counts(db),
            "active_category": category,
            "groups": groups,
            "usd_try": fx.usd_try if fx else None,
            "service_count": len(groups),
            "channel_filter": channel_filter,
            "channel_filters": list(ChannelFilter),
        },
    )


@router.get("/zamlar", response_class=HTMLResponse)
def increases_page(
    request: Request,
    donem: str | None = None,
    kategori: str | None = None,
    sayfa: str | None = None,
    db: Session = Depends(get_db),
):
    today = today_istanbul()
    period = IncreasePeriod.parse(donem)
    category = None
    if kategori:
        category = db.scalars(select(Category).where(Category.slug == kategori)).one_or_none()
    summaries = load_summaries(db, today, category_id=category.id if category else None)
    page = paginate(list_increases(summaries, today, period), _parse_page(sayfa))

    def url(**changes) -> str:
        params = {"donem": period.value if period else None, "kategori": category.slug if category else None}
        params.update(changes)
        query = urlencode({k: v for k, v in params.items() if v})
        return "/zamlar" + (f"?{query}" if query else "")

    return templates.TemplateResponse(
        request,
        "increases.html",
        {
            "page": page,
            "period": period,
            "periods": list(IncreasePeriod),
            "category": category,
            "categories": category_counts(db),
            "period_urls": [(None, "Tümü", url(donem=None))]
            + [(p, p.label, url(donem=p.value)) for p in IncreasePeriod],
            "prev_url": url(sayfa=page.number - 1 if page.number > 2 else None) if page.has_prev else None,
            "next_url": url(sayfa=page.number + 1) if page.has_next else None,
        },
    )


def _parse_page(value: str | None) -> int | None:
    """Geçersiz sayfa numarası hata vermez, 1. sayfa gösterilir."""
    return int(value) if value and value.isdecimal() and len(value) < 6 else None


@router.get("/karsilastir", response_class=HTMLResponse)
def compare_page(request: Request, s: list[str] = Query(default=[]), db: Session = Depends(get_db)):
    services = active_services(db)
    selection = parse_selection(s, {svc.slug for svc in services})
    today = today_istanbul()
    by_slug = {
        summary.service.slug: summary
        for slug in selection.slugs
        for summary in load_summaries(db, today, slug=slug)
    }
    summaries = [by_slug[slug] for slug in selection.slugs if slug in by_slug]
    rows = build_rows(summaries) if len(summaries) >= 2 else []
    return templates.TemplateResponse(
        request,
        "compare.html",
        {
            "selection": selection,
            "summaries": summaries,
            "rows": rows,
            "wins": count_wins(rows),
            "suggestions": suggested_groups(services, selection.slugs),
            "services": services,
            "slots": [selection.slugs[i] if i < len(selection.slugs) else None for i in range(MAX_SERVICES)],
            "canonical": "/karsilastir" + (f"?s={','.join(selection.slugs)}" if selection.slugs else ""),
        },
    )


@router.get("/aboneliklerim", response_class=HTMLResponse)
def my_subscriptions_page(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(
        request,
        "my_subscriptions.html",
        {
            "groups": subscription_options(load_summaries(db, today_istanbul())),
            "fx": latest_fx_rate(db),
            "tax_excluded": TAX_EXCLUDED,
        },
    )


@router.get("/ara", response_class=HTMLResponse)
def search_page(request: Request, q: str = "", db: Session = Depends(get_db)):
    query = q.strip()[:MAX_QUERY_LENGTH]
    hits = search_services(active_services(db), query) if query else []
    return templates.TemplateResponse(request, "search.html", {"query": query, "hits": hits})


# Resmi sayfası TL fiyatı vergisiz gösteren servisler (sayfada "vergiler dahil değildir" yazar)
TAX_EXCLUDED = {"grok", "coursera-plus"}
# Başka servise katılan servislerin eski adresleri
MOVED = {"x-premium": "grok"}


@router.get("/{slug}", response_class=HTMLResponse)
def service_page(request: Request, slug: str, db: Session = Depends(get_db)):
    if slug in RESERVED_SLUGS or not _SLUG.match(slug):
        raise HTTPException(status_code=404)
    today = today_istanbul()
    summaries = load_summaries(db, today, slug=slug)
    if not summaries:
        if slug in MOVED:
            return RedirectResponse(request.url_for("service_page", slug=MOVED[slug]).path, status_code=301)
        raise HTTPException(status_code=404)
    summary = summaries[0]
    service = summary.service

    headline = summary.headline
    fx = latest_fx_rate(db)
    series = chart_series(summary, today)
    return templates.TemplateResponse(
        request,
        "service.html",
        {
            "summary": summary,
            "service": service,
            "package_rows": package_rows(group_packages(summary.plans)),
            "best": summary.cheapest_monthly(fx.usd_try if fx else None),
            "has_usd": any(p.plan.currency == Currency.USD for p in summary.plans),
            "tax_excluded": slug in TAX_EXCLUDED,
            "last_check": last_check_time(db, service.id),
            "copy_day": last_copy_day(db, service.id),
            # Okuyucusu olmayan servis: fiyatın resmi kaynakta en son elle görüldüğü an
            "manual_check": max((h.observed_at for p in summary.plans for h in p.history), default=None),
            "announcements": active_announcements(db, service.id, today),
            "chart": {
                "series": series,
                "selected": headline.plan.id if headline else (series[0]["id"] if series else None),
            },
            "today": today,
            "meta_description": _service_description(summary),
        },
    )


def _service_description(summary) -> str:
    name = summary.service.name
    headline = summary.headline
    if headline is None:
        return (
            f"{name} Türkiye fiyatları: doğrulanmış fiyat bekleniyor. "
            "Fiyatlar sadece servisin resmi sayfasından alınır."
        )
    current = headline.current
    text = (
        f"{name} güncel Türkiye fiyatları: {headline.plan.name} paketi "
        f"{format_money(current.amount, current.currency)}{PERIOD_SUFFIX[headline.plan.period]}."
    )
    if summary.timing_text:
        text += f" En son fiyat tarihi: {summary.timing_text}."
    return text + " Tüm paketler, fiyat geçmişi ve zamlar."
