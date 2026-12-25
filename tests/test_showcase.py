"""Gezilebilir kopya (scripts/showcase.py): linkler çalışır, form ve gizli bilgi taşımaz, fiyat günü yazar."""

import json
import re
from collections.abc import Iterator
from datetime import date
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from selectolax.lexbor import LexborHTMLParser
from sqlalchemy.orm import Session

from app.db import get_db
from app.main import app
from app.models.enums import Currency, Period
from scripts.showcase import Showcase, compare_values, folder, page_key
from tests.factories import add_price, make_category, make_plan, make_service

TODAY = date(2026, 12, 5)
SITE, REPO = "https://ornek.github.io/proje", "https://github.com/ornek/proje"


@pytest.fixture
def client(db: Session, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr("app.routers.public.today_istanbul", lambda: TODAY)
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app, follow_redirects=False) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def services(db: Session):
    music = make_category(db, "Müzik")
    for slug, monthly, yearly, currency in (("birinci", "50.00", "500.00", Currency.TRY), ("ikinci", "80.00", None, Currency.TRY),
                                            ("dolarli", "10.00", None, Currency.USD)):
        service = make_service(db, slug.title(), music, slug=slug)
        plan = make_plan(db, service, currency=currency)
        add_price(db, plan, "40.00" if slug == "birinci" else monthly, date(2026, 1, 1))
        if slug == "birinci":
            add_price(db, plan, monthly, date(2026, 11, 1))
        if yearly:
            add_price(db, make_plan(db, service, period=Period.YEARLY), yearly, date(2026, 1, 1))
    return music


def build(client: TestClient, db: Session, out: Path) -> list[str]:
    def fetch(url: str) -> tuple[int, str]:
        response = client.get(url)
        return response.status_code, response.text

    showcase = Showcase(fetch, out, site_url="http://localhost:8000", public_url=SITE, repo_url=REPO, day=date(2026, 12, 4))
    return showcase.build(compare_values(db, TODAY))


def test_addresses_with_filters_become_folders():
    assert folder("/") == "" and folder("/netflix") == "netflix/"
    assert folder("/zamlar?kategori=muzik&donem=6-ay&sayfa=2") == "zamlar/donem-6-ay/kategori-muzik/sayfa-2/"
    # Sayfayı değiştirmeyen ekler ayrı sayfa açmaz
    assert page_key("/alarm?servis=netflix") == "/alarm" and page_key("/karsilastir?s=a,b") == "/karsilastir"


def test_every_link_in_the_copy_opens_a_file(client, db, services, tmp_path):
    pages = build(client, db, tmp_path)
    assert {"/", "/birinci", "/ikinci", "/zamlar?donem=6-ay", f"/zamlar?donem=6-ay&kategori={services.slug}",
            f"/kategori/{services.slug}?kanal=web", "/?sirala=en-ucuz"} <= set(pages)
    checked = 0
    for page in tmp_path.rglob("*.html"):
        for url in re.findall(r'\s(?:href|src|action|data-api|data-logo)="([^"]+)"', page.read_text()):
            url = unescape(url)
            if url.startswith(SITE):
                url = "/proje" + url[len(SITE):]
            if url.startswith(("https://", "#")):
                continue
            path = urlsplit(url).path
            assert path.startswith("/proje/"), (page, url)
            target = tmp_path / path[len("/proje/"):]
            assert (target / "index.html" if path.endswith("/") else target).is_file(), (page, url)
            checked += 1
    assert checked > 200


def test_copy_has_no_forms_that_send_data_and_is_hidden_from_search_engines(client, db, services, tmp_path):
    build(client, db, tmp_path)
    for page in tmp_path.rglob("*.html"):
        html = page.read_text()
        assert 'method="post"' not in html and "csrf" not in html and "yonetim" not in html and "localhost" not in html, page
        assert html.count('name="robots"') == 1 and 'content="noindex"' in html, page
        if page.name == "index.html" or page.name == "404.html":
            assert "4 Aralık 2026 tarihlidir" in html and "Content-Security-Policy" in html and REPO in html, page
    assert "Bu form gezilebilir kopyada kapalı." in (tmp_path / "alarm" / "index.html").read_text()
    assert "toplanmaz" in (tmp_path / "gizlilik" / "index.html").read_text()
    assert (tmp_path / ".nojekyll").is_file()


def test_search_uses_the_folder_of_the_copy(client, db, services, tmp_path):
    build(client, db, tmp_path)
    assert '"/proje/" + encodeURIComponent(service.slug) + "/"' in (tmp_path / "static/js/search.js").read_text()
    names = [s["ad"] for s in json.loads((tmp_path / "api/servisler.json").read_text())["servisler"]]
    assert sorted(names) == ["Birinci", "Dolarli", "Ikinci"]


def test_compare_parts_carry_values_but_no_verdict(client, db, services, tmp_path):
    build(client, db, tmp_path)
    tree = LexborHTMLParser((tmp_path / "karsilastir/parcalar.html").read_text())
    rows = {part.attributes["data-servis"]: [(r.attributes["data-deger"] or "", r.attributes["data-grup"]) for r in part.css(".duel-row")]
            for part in tree.css("[data-servis]")}
    assert rows["birinci"] == [("50.00", "TRY/monthly"), ("50.00", "TRY/monthly"), ("600.00", "TRY/"), ("500.00", "TRY/yearly"), ("25.0", "/")]
    assert rows["dolarli"][0] == ("10.00", "USD/monthly")  # TL ile yarışmaz: grubu ayrı
    assert not tree.css(".duel-bar, .best-label, .vs-wins, .is-best, .is-leader")


def test_wrong_page_or_full_folder_stops_the_build(client, db, services, tmp_path):
    (tmp_path / "eski.html").write_text("x")
    with pytest.raises(RuntimeError, match="boş değil"):
        build(client, db, tmp_path)
    broken = Showcase(lambda url: (500, ""), tmp_path / "yeni", site_url="http://localhost:8000", public_url=SITE, repo_url=REPO, day=TODAY)
    with pytest.raises(RuntimeError, match="HTTP 500"):
        broken.build({})
