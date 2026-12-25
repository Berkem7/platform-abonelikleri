"""Geçmiş fiyat (Internet Archive), duyurulan zam, yönetim uyarıları ve arama motoru sayfaları."""

import json
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.fetchers.base import ParseError
from app.models import AlertDelivery, AlertSubscription, Announcement, CheckRun, PricePoint
from app.models.enums import AnnouncementStatus, CheckTrigger, SourceType
from app.routers import admin_tools
from app.schemas.admin import AnnouncementForm, ArchivePriceForm, PriceForm
from app.services import announcements, history, review
from app.services.admin_warnings import admin_warnings
from tests.factories import add_price, make_plan, make_service
from tests.test_admin import admin, client, clock, fresh_limiter, login, totp_key  # noqa: F401
from tests.test_fetchers import FakeSite

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
TODAY = NOW.date()
COPY = "https://web.archive.org/web/20250310101112/https://www.example.com/tr/fiyat"


@pytest.fixture
def plan(db):
    plan = make_plan(db, make_service(db, "Netflix", slug="netflix"))
    add_price(db, plan, "200", date(2026, 6, 1))
    return plan


def archive(**kw):
    return ArchivePriceForm(**{"amount": "100", "effective_from": "2025-03-10", "archive_url": COPY} | kw)


# ---------- Geçmiş fiyat ----------


def test_archive_price_is_added_without_alarm_or_changing_current(db, plan):
    db.add(AlertSubscription(email="a@example.com", service=plan.service, confirmed_at=NOW))
    point = history.add_archive_price(db, plan, "admin", archive(), NOW)
    assert point.source_type == SourceType.ARCHIVE and point.source_url == COPY
    assert str(review.current_approved(db, plan.id, TODAY).amount) == "200.00"
    assert db.scalars(select(AlertDelivery)).all() == []


@pytest.mark.parametrize("kw, text", [
    ({"effective_from": "2025-03-11"}, "kopyanın tarihinden"),
    ({"archive_url": COPY.replace("example.com", "haber.com")}, "resmi sitesinde"),
    ({"archive_url": COPY.replace("20250310", "20269910")}, "geçersiz"),
    ({"archive_url": COPY.replace("20250310", "20261210"), "effective_from": "2026-12-01"}, "yayındaki fiyattan yeni"),
])
def test_wrong_archive_price_is_rejected(db, plan, kw, text):
    with pytest.raises(review.ReviewError, match=text):
        history.add_archive_price(db, plan, "admin", archive(**kw), NOW)


def test_old_price_never_becomes_the_current_one(db, plan):
    history.add_archive_price(db, plan, "admin", archive(), NOW)
    with pytest.raises(review.ReviewError, match="aynı tarihte"):
        history.add_archive_price(db, plan, "admin", archive(amount="90"), NOW)
    empty = make_plan(db, plan.service, "Aile")
    with pytest.raises(review.ReviewError, match="güncel fiyatını"):
        history.add_archive_price(db, empty, "admin", archive(), NOW)


def test_only_archive_links_are_accepted():
    for bad in ("https://example.com", "https://web.archive.org.kotu.com/web/20250310101112/https://a.com", "javascript:alert(1)"):
        with pytest.raises(ValueError):
            archive(archive_url=bad)


def test_copies_are_listed_newest_first():
    rows = [["timestamp", "original"], ["20240101000000", "https://e.com/a"], ["20250101000000", "https://e.com/a"], ["20250201000000", "javascript:x"]]
    copies = history.list_copies(FakeSite([(200, json.dumps(rows))]).client([]), "https://e.com/a")
    assert [c.day.year for c in copies] == [2025, 2024] and copies[0].url == "https://web.archive.org/web/20250101000000/https://e.com/a"
    assert history.list_copies(FakeSite([(200, "[]")]).client([]), "https://e.com/a") == []
    with pytest.raises(ParseError):
        history.list_copies(FakeSite([(200, "<html>")]).client([]), "https://e.com/a")


def test_history_page_flow(client, db, admin, clock, plan, monkeypatch):  # noqa: F811
    clock.value = NOW
    csrf = login(client, admin[1], clock)
    rows = [["timestamp", "original"], ["20250310101112", "https://www.example.com/tr/fiyat"]]
    monkeypatch.setattr(admin_tools, "archive_client_factory", lambda: FakeSite([(200, json.dumps(rows))]).client([]))
    assert "https://example.com/tr" in client.get(f"/yonetim/gecmis?paket={plan.id}").text
    assert COPY in client.get(f"/yonetim/gecmis?paket={plan.id}&adres=https://example.com/tr").text
    assert "resmi sitesinde" in client.get(f"/yonetim/gecmis?paket={plan.id}&adres=http://169.254.169.254/").text
    form = {"csrf_token": csrf, "amount": "100", "effective_from": "2025-03-10", "archive_url": COPY}
    assert client.post(f"/yonetim/gecmis/{plan.id}", data=form | {"amount": "x"}).status_code == 400
    assert client.post(f"/yonetim/gecmis/{plan.id}", data=form | {"csrf_token": "x"}).status_code == 403
    assert "Geçmiş fiyat eklendi" in client.post(f"/yonetim/gecmis/{plan.id}", data=form).text
    page = client.get("/netflix").text
    assert "+%100,0" in page and "görüldü: Mart 2025" in page


# ---------- Duyurulan zam ----------


def announce(db, plan, day=TODAY + timedelta(days=10)):
    form = AnnouncementForm(plan_id=plan.id, new_amount="250", effective_date=day, source_url="https://example.com/duyuru")
    return announcements.announce(db, plan, form, TODAY)


def test_announcement_lifecycle(db, plan):
    item = announce(db, plan)
    with pytest.raises(announcements.AnnouncementError, match="zaten var"):
        announce(db, plan)
    assert admin_warnings(db, NOW) == []
    late = " ".join(admin_warnings(db, NOW + timedelta(days=10)))
    assert "duyurulan zammın tarihi geldi" in late
    form = PriceForm(amount="250", effective_from=item.effective_date, source_url="https://example.com/tr")
    review.add_manual_price(db, plan, "admin", form, NOW + timedelta(days=10))
    assert item.status == AnnouncementStatus.CONFIRMED and admin_warnings(db, NOW + timedelta(days=10)) == []


def test_announcement_must_be_in_future(db, plan):
    with pytest.raises(announcements.AnnouncementError, match="bugünden sonra"):
        announce(db, plan, TODAY)


def test_announcement_page(client, db, admin, clock, plan):  # noqa: F811
    csrf = login(client, admin[1], clock)
    form = {"csrf_token": csrf, "plan_id": plan.id, "new_amount": "250", "effective_date": "2099-01-01", "source_url": "https://example.com/d"}
    assert client.post("/yonetim/duyurular", data=form | {"source_url": "http://x"}).status_code == 400
    assert "250,00 ₺" in client.post("/yonetim/duyurular", data=form).text
    assert "Duyurulan zam" in client.get("/netflix").text
    item = db.scalars(select(Announcement)).one()
    client.post(f"/yonetim/duyurular/{item.id}/iptal", data={"csrf_token": csrf})
    assert "Duyurulan zam" not in client.get("/netflix").text


# ---------- Uyarılar, arama motorları ----------


def test_warns_when_checks_stop(db, plan):
    db.add(CheckRun(service=plan.service, started_at=NOW - timedelta(hours=25), trigger=CheckTrigger.SCHEDULE))
    db.flush()
    assert admin_warnings(db, NOW) == []
    assert "kontrol edildi" in admin_warnings(db, NOW + timedelta(hours=2))[0]


def test_tools_need_login(client, db):  # noqa: F811
    for path in ("gecmis", "duyurular", "bildirimler"):
        assert client.get(f"/yonetim/{path}", follow_redirects=False).status_code == 303
    assert client.post("/yonetim/gecmis/1", follow_redirects=False).status_code == 303


def test_robots_and_sitemap(client, db, plan):  # noqa: F811
    hidden = make_service(db, "Gizli", slug="gizli-servis", is_active=False)
    robots = client.get("/robots.txt").text
    assert "Disallow: /yonetim" in robots and "Sitemap: http" in robots
    res = client.get("/sitemap.xml")
    urls = [n.text for n in ET.fromstring(res.content).iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert any(u.endswith("/netflix") for u in urls) and not any(hidden.slug in u or "yonetim" in u for u in urls)
    assert len(urls) == len(set(urls))
    for url in urls:
        page = client.get("/" + url.split("/", 3)[3])
        assert page.status_code == 200, url
        assert page.text.count('rel="canonical"') == 1 and page.text.count('property="og:title"') == 1, url


def test_method_page(client):  # noqa: F811
    text = client.get("/yontem").text
    assert "Internet Archive" in text and "resmi kaynak" in text
    times = " ve ".join(f"{h:02d}.{m:02d}" for h, m in get_settings().check_time_list)
    assert times in text  # sayfadaki saatler ayardan gelir
