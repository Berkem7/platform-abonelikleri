"""Zam haberi uyarısı: haber sitelerinin RSS başlıklarında adı geçen servisin resmi sayfasına hemen bakılır.

- Sadece başlıkta servis adı ve zam/fiyat artışı sözü birlikte geçiyor mu diye bakılır.
- Haberdeki fiyat KULLANILMAZ ve kaydedilmez; haber sadece "git, resmi sayfaya bak" uyarısıdır.
- Haberi çıkan servisin resmi sayfası hemen ekstra kontrol edilir. Habere dayanarak e-posta GİTMEZ; e-posta ancak fiyat
  resmi sayfada değişirse gider (sadece kesin zam yazılır).
- Aynı haber bir kez işlenir; aynı servis için QUIET_TIME içinde ikinci ekstra kontrol yapılmaz (aynı zammı
  birçok site yazar).
"""

import hashlib
import logging
import re
import xml.etree.ElementTree as ET  # nosec B405 — DOCTYPE/ENTITY içeren dosya okunmadan reddedilir
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.fetchers.base import FetchError, PageClient, ParseError
from app.models import NewsAlert, Service
from app.text import search_fold

logger = logging.getLogger("app.news")

# robots.txt'si izin veren siteler (22.12.2026'da denendi). Google Haberler ve Webrazzi izin vermiyor.
FEEDS = (
    "https://www.webtekno.com/rss.xml",
    "https://www.donanimhaber.com/rss/tum/",
    "https://shiftdelete.net/feed",
    "https://www.technopat.net/feed/",
    "https://www.log.com.tr/feed/",
    "https://www.chip.com.tr/rss",
    "https://www.teknoblog.com/feed/",
    "https://www.technotoday.com.tr/feed/",
    # Genel haber ve ekonomi siteleri: zam haberini teknoloji sitelerinden önce verebiliyor
    "https://www.hurriyet.com.tr/rss/teknoloji",
    "https://www.hurriyet.com.tr/rss/ekonomi",
    "https://www.aa.com.tr/tr/rss/default?cat=ekonomi",
    "https://www.trthaber.com/ekonomi_articles.rss",
    "https://www.cnnturk.com/feed/rss/ekonomi/news",
    "https://www.haberturk.com/rss/ekonomi.xml",
    "https://www.sozcu.com.tr/feeds-rss-category-ekonomi",
    "https://www.dunya.com/rss",
    "https://www.bloomberght.com/rss",
)
MAX_AGE = timedelta(days=7)
QUIET_TIME = timedelta(days=2)

# Başlıkta aranacak adlar; burada olmayan servis kendi adıyla aranır.
ALIASES: dict[str, tuple[str, ...]] = {
    "adobe-cc": ("adobe", "photoshop"),
    "amazon-prime": ("amazon prime", "prime video"),
    "apple-tv-plus": ("apple tv+", "apple tv"),
    "bein-connect": ("bein connect", "bein"),
    "claude": ("claude",),
    "coursera-plus": ("coursera",),
    "d-smart-go": ("d-smart", "d smart"),
    "discord-nitro": ("discord",),
    "disney-plus": ("disney+", "disney"),
    "exxen-spor": ("exxen",),
    "character-ai": ("character.ai", "character ai"),
    "geforce-now": ("geforce now",),
    "google-ai": ("google ai", "gemini"),
    "grok": ("grok", "x premium", "x abonelik"),
    "hbo-max": ("hbo max",),
    "hepsiburada-premium": ("hepsiburada premium",),
    "icloud-plus": ("icloud",),
    "linkedin-premium": ("linkedin",),
    "meta-verified": ("meta verified",),
    "nba-league-pass": ("league pass",),
    "microsoft-365": ("microsoft 365", "office 365"),
    "ps-plus": ("playstation plus", "ps plus"),
    "snapchat-plus": ("snapchat",),
    "ubisoft-plus": ("ubisoft+", "ubisoft plus"),
    # "tabii" günlük dilde de geçer: tek başına aranmaz
    "tabii": ("trt tabii", "tabii premium", "tabii abonelik", "tabii uyelik"),
    "telegram-premium": ("telegram",),
    "trendyol-plus": ("trendyol plus",),
    "tv-plus": ("tv+", "turkcell tv"),
    "x-premium": ("x premium",),
    "xbox-game-pass": ("game pass",),
    "youtube-premium": ("youtube premium", "youtube music", "youtube"),
}
# "zaman", "ücretsiz" ve "artık" zam sözü sayılmaz
_RAISE = re.compile(
    r"\bzam(?:[ml]\w*|a|da|dan)?\b"
    r"|\bpahalan\w*"
    r"|\b(?:fiyat|ucret(?!siz))\w*\b.*\b(?:art(?!ik\b)\w*|yuksel\w*|guncel\w*|degis\w*|yeni\w*|pahali\w*)\b"
    r"|\b(?:art(?!ik\b)\w*|yuksel\w*|guncel\w*|degis\w*|yeni\w*|pahali\w*)\b.*\b(?:fiyat|ucret(?!siz))\w*\b"
)


@dataclass(frozen=True)
class NewsItem:
    title: str
    url: str
    published: datetime | None


@dataclass
class NewsScan:
    feeds_ok: int = 0
    matched: list[NewsAlert] = field(default_factory=list)  # yeni haberler: servis hemen kontrol edilecek


def _fold(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", search_fold(text).replace("+", " plus ")).split())


def parse_feed(xml_text: str) -> list[NewsItem]:
    if re.search(r"<!(?:DOCTYPE|ENTITY)", xml_text, re.I):
        raise ParseError("RSS dosyası beklenmeyen tanım içeriyor; okunmadı.")
    try:
        root = ET.fromstring(xml_text.strip().encode())  # nosec B314 — bkz. import notu
    except ET.ParseError as exc:
        raise ParseError(f"RSS dosyası XML değil: {exc}") from exc
    items = []
    for node in root.iter("item"):
        title = " ".join((node.findtext("title") or "").split())
        url = (node.findtext("link") or "").strip()
        if not title or urlsplit(url).scheme not in ("http", "https"):
            continue
        try:
            published = parsedate_to_datetime(node.findtext("pubDate") or "")
            published = published if published.tzinfo else published.replace(tzinfo=UTC)
        except ValueError:
            published = None
        items.append(NewsItem(title[:300], url[:500], published))
    return items


def match_services(title: str, names: dict[str, tuple[str, ...]]) -> set[str]:
    """Başlıkta zam sözüyle birlikte adı geçen servislerin slug'ları. names: slug → aranacak adlar."""
    text = _fold(title)
    if not _RAISE.search(text):
        return set()
    aliases: dict[str, set[str]] = {}
    for slug, values in names.items():
        for value in values:
            aliases.setdefault(_fold(value), set()).add(slug)
    found: set[str] = set()
    # Uzun ad önce ve metinden silinerek aranır: "Apple TV+" haberi "TV+" sayılmasın
    for alias in sorted(aliases, key=len, reverse=True):
        text, hits = re.subn(rf"\b{re.escape(alias)}\b", "|", text)
        if hits:
            found |= aliases[alias]
    return found


def scan_news(db: Session, client: PageClient, now: datetime) -> NewsScan:
    """Beslemeleri okur, yeni eşleşmeleri kaydeder. Commit etmez. Okunamayan besleme diğerlerini durdurmaz."""
    scan = NewsScan()
    services = {s.slug: s for s in db.scalars(select(Service).where(Service.is_active.is_(True)))}
    names = {slug: ALIASES.get(slug, (s.name,)) for slug, s in services.items()}
    for feed in FEEDS:
        try:
            items = parse_feed(client.get(feed).text)
        except FetchError as exc:
            logger.warning("Haber beslemesi okunamadı (%s): %s", urlsplit(feed).netloc, exc)
            continue
        scan.feeds_ok += 1
        for item in items:
            if item.published is not None and now - item.published > MAX_AGE:
                continue
            for slug in sorted(match_services(item.title, names)):
                alert = _record(db, services[slug], item, now)
                if alert is not None and alert.notified:
                    scan.matched.append(alert)
    return scan


def _record(db: Session, service: Service, item: NewsItem, now: datetime) -> NewsAlert | None:
    """Haberi kaydeder; daha önce görülmüşse None. Servis bu haberle yeni kontrol edildiyse notified=False olur."""
    url_hash = hashlib.sha256(item.url.encode()).hexdigest()
    seen = select(NewsAlert.id).where(NewsAlert.service_id == service.id, NewsAlert.url_hash == url_hash)
    if db.scalars(seen).first() is not None:
        return None
    recent = select(NewsAlert.id).where(
        NewsAlert.service_id == service.id, NewsAlert.notified.is_(True), NewsAlert.found_at > now - QUIET_TIME
    )
    notify = db.scalars(recent).first() is None
    alert = NewsAlert(service=service, title=item.title, url=item.url, url_hash=url_hash, found_at=now, notified=notify)
    db.add(alert)
    db.flush()
    return alert
