"""Zam haberi uyarısı: başlık eşleştirme, tekrar etmeme ve ekstra resmi sayfa kontrolü."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from email.utils import format_datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.fetchers.base import ParseError
from app.models import CheckRun, NewsAlert, PricePoint, Service
from app.models.enums import CheckMode, CheckTrigger
from app.scheduler.jobs import run_news_scan
from app.services.news import ALIASES, FEEDS, QUIET_TIME, match_services, parse_feed, scan_news
from tests.test_checks import evidence_dir, memory_email, seeded, service  # noqa: F401 (fixture'lar)
from tests.test_fetchers import FakeSite, fixture_responses

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
EMPTY = "<rss><channel></channel></rss>"


def feed(*titles: str, date: str = "Tue, 22 Dec 2026 10:00:00 +0300", site: str = "a") -> str:
    items = "".join(
        f"<item><title><![CDATA[ {t} ]]></title><link>https://{site}.example/{i}</link><pubDate>{date}</pubDate></item>"
        for i, t in enumerate(titles)
    )
    return f"<?xml version='1.0' encoding='utf-8'?><rss><channel>{items}</channel></rss>"


def site_with(*feeds: str, extra=()) -> FakeSite:
    pages = [*feeds, *[EMPTY] * (len(FEEDS) - len(feeds))]
    return FakeSite([(200, p) for p in pages] + [(200, p) for p in extra])


@pytest.fixture
def session_factory(connection):
    return sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)


@pytest.fixture
def names(seeded):
    return {s.slug: ALIASES.get(s.slug, (s.name,)) for s in seeded.scalars(select(Service))}


@pytest.mark.parametrize("title", [
    "{} abonelik fiyatlarına zam geldi", "{} zamlandı", "{} Türkiye'ye dev zam!", "{} üyelik ücretleri arttı",
    "{} pahalandı: işte yeni tarife", "{} yeni fiyatlarını duyurdu", "Bir zam da {} cephesinden",
])
def test_every_active_service_is_matched_by_its_name(seeded, names, title):
    active = seeded.scalars(select(Service).where(Service.is_active.is_(True))).all()
    missed = [s.slug for s in active if s.slug != "tabii" and s.slug not in match_services(title.format(s.name), names)]
    assert missed == []
    assert "tabii" in match_services(title.format("TRT tabii"), names)  # yalın "tabii" günlük dilde de geçer


@pytest.mark.parametrize(("title", "expected"), [
    ("Xbox Game Pass'e dev zam!", {"xbox-game-pass"}),
    ("EXXEN ABONELİK ÜCRETLERİ ZAMLANDI", {"exxen", "exxen-spor"}),
    ("Hepsiburada Premium fiyatları arttı", {"hepsiburada-premium"}),
    ("Netflix ve Disney+ yeni fiyatlarını açıkladı", {"netflix", "disney-plus"}),
    ("Apple TV+ üyeliğine zam geldi", {"apple-tv-plus"}),  # "TV+" (Turkcell) sayılmaz
    ("TV+ paketlerine zam", {"tv-plus"}),
    ("X Abonelik fiyatları güncellendi: Grok da zamlandı", {"grok"}),
    ("Character.AI abonelik ücretini artırdı", {"character-ai"}),
    ("Tabii ki zam geldi: telefon fiyatları", set()),  # günlük dildeki "tabii"
    ("Netflix ne zaman yeni bölüm yayınlıyor?", set()),
    ("Netflix'in yeni oyunu ücretsiz oldu", set()),
    ("Telefon fiyatlarına zam geliyor", set()),
])
def test_match_services(names, title, expected):
    assert match_services(title, names) == expected


def test_parse_feed():
    [item] = parse_feed(feed("Exxen'e zam"))
    assert item.title == "Exxen'e zam" and item.url == "https://a.example/0"
    assert item.published == datetime(2026, 12, 22, 7, 0, tzinfo=UTC)
    assert parse_feed(feed("Exxen'e zam", date="bozuk"))[0].published is None
    assert parse_feed(feed("Exxen'e zam").replace("https://", "javascript:")) == []
    for bad in ("<html>", '<!DOCTYPE x [<!ENTITY a "b">]>' + EMPTY):
        with pytest.raises(ParseError):
            parse_feed(bad)


def test_every_alias_belongs_to_a_service(seeded):
    assert set(ALIASES) <= set(seeded.scalars(select(Service.slug)))


@pytest.mark.parametrize("slug", ["hepsiburada-premium", "spotify"])
def test_news_triggers_an_official_check_and_never_an_email(seeded, session_factory, engine, memory_email, slug):
    """Haber kesin bilgi değildir: resmi sayfaya hemen bakılır, haberdeki fiyat hiçbir yere yazılmaz."""
    svc = service(seeded, slug)
    prices = seeded.scalar(select(func.count(PricePoint.id)).where(PricePoint.amount == Decimal("999.90")))
    today = format_datetime(datetime.now(UTC))  # run_news_scan gerçek saati kullanır; 7 günden eski haber sayılmaz
    site = site_with(*[feed(f"{svc.name} zamlandı: 999,90 TL oldu", date=today, site=s) for s in "abc"])
    site.page_responses += fixture_responses(slug)
    assert run_news_scan(session_factory, engine, client_factory=lambda: site.client([])) == len(FEEDS)
    [check] = seeded.scalars(select(CheckRun)).all()  # üç site yazsa da tek ekstra kontrol
    assert check.service_id == svc.id and check.trigger == CheckTrigger.EARLY_WARNING
    assert memory_email == [] and len(seeded.scalars(select(NewsAlert)).all()) == 3
    assert seeded.scalar(select(func.count(PricePoint.id)).where(PricePoint.amount == Decimal("999.90"))) == prices


def test_manual_service_is_not_requested_after_news(seeded, session_factory, engine, memory_email):
    service(seeded, "spotify").check_mode = CheckMode.MANUAL
    seeded.commit()
    site = site_with(feed("Spotify'a zam geldi"))
    run_news_scan(session_factory, engine, client_factory=lambda: site.client([]))
    assert seeded.scalars(select(CheckRun)).all() == [] and memory_email == []


def test_quiet_time_and_old_news(seeded):
    def scan(page, now):
        return scan_news(seeded, site_with(page).client([]), now).matched

    assert len(scan(feed("Hepsiburada Premium'a zam"), NOW)) == 1
    later = NOW + QUIET_TIME + timedelta(hours=1)
    assert len(scan(feed("Hepsiburada Premium'a yine zam", site="b"), later)) == 1
    assert scan(feed("Hepsiburada Premium'a zam", site="c", date="Tue, 01 Dec 2026 10:00:00 +0300"), later) == []


def test_unreadable_feed_does_not_stop_others(seeded):
    site = FakeSite([(403, "engel"), (200, "<html>"), (200, feed("Exxen zamlandı")), *[(200, EMPTY)] * (len(FEEDS) - 3)])
    scan = scan_news(seeded, site.client([]), NOW)
    assert scan.feeds_ok == len(FEEDS) - 2
    assert {a.service.slug for a in scan.matched} == {"exxen", "exxen-spor"}
