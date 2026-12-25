"""Arama: Türkçe eşleştirme, /ara sayfası, /api/servisler ve üst menü."""

import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import get_db
from app.main import app
from app.services.search import search_services
from app.text import search_fold
from scripts.seed import DEFAULT_SEED_PATH, load_seed, run_seed
from tests.factories import make_service


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def seeded(db: Session) -> Session:
    run_seed(db, load_seed(DEFAULT_SEED_PATH))
    db.flush()
    return db


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Çay", "cay"),
        ("IŞIK", "isik"),
        ("İstanbul", "istanbul"),
        ("Öğrenci Üyeliği", "ogrenci uyeligi"),
        ("  Disney+   Plus ", "disney+ plus"),
        ("Yapay Zekâ", "yapay zeka"),
        ("Café", "cafe"),
    ],
)
def test_search_fold(text, expected):
    assert search_fold(text) == expected


def names(services, query):
    return [h.service.name for h in search_services(services, query)]


def test_search_ranking_and_turkish_matching(db: Session):
    services = [
        make_service(db, n)
        for n in ("Çay TV", "Bulut Çay", "Mutfakçay", "Spotify", "Exxen", "Exxen Spor", "S Sport Plus")
    ]
    assert names(services, "cay") == ["Çay TV", "Bulut Çay", "Mutfakçay"]  # başta, kelime başı, içinde
    assert names(services, "ÇAY") == ["Çay TV", "Bulut Çay", "Mutfakçay"]
    assert names(services, "exxen") == ["Exxen", "Exxen Spor"]
    assert names(services, "spor") == ["Exxen Spor", "S Sport Plus"]
    assert names(services, "") == []
    assert names(services, "   ") == []
    assert names(services, "yok") == []


def test_search_matches_slug(db: Session):
    s = make_service(db, "YouTube Premium", slug="youtube-premium")
    assert names([s], "youtube prem") == ["YouTube Premium"]


def test_search_page(client: TestClient, seeded: Session):
    html = client.get("/ara", params={"q": "spot"}).text
    assert "Spotify" in html
    assert "1 sonuç" in html
    assert 'href="/spotify"' in html
    assert 'content="noindex"' in html


def test_search_page_turkish(client: TestClient, seeded: Session):
    assert "Disney+" in client.get("/ara", params={"q": "DİSNEY"}).text
    assert "Yapay Zekâ" in client.get("/ara", params={"q": "chatgpt"}).text


def test_search_page_no_results_and_empty(client: TestClient, seeded: Session):
    assert "ile eşleşen servis bulunamadı" in client.get("/ara", params={"q": "zzzz"}).text
    assert "Üst menüdeki kutuya" in client.get("/ara").text


def test_search_query_is_escaped_and_limited(client: TestClient, seeded: Session):
    html = client.get("/ara", params={"q": "<script>alert(1)</script>"}).text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    long = client.get("/ara", params={"q": "a" * 500}).text
    assert "a" * 101 not in long


def test_api_services(client: TestClient, seeded: Session, db: Session):
    make_service(db, "Gizli", slug="gizli", is_active=False)
    res = client.get("/api/servisler")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/json; charset=utf-8"
    services = res.json()["servisler"]
    assert len(services) == 85
    assert "gizli" not in {s["slug"] for s in services}
    assert set(services[0]) == {"ad", "slug", "harfler", "logo", "kategori", "kategori_id"}  # fiyat yok
    names_ = [s["ad"] for s in services]
    assert names_.index("Canva") < names_.index("ChatGPT") < names_.index("Claude")


def test_header_has_search_and_nav(client: TestClient, seeded: Session):
    html = client.get("/").text
    assert '<form class="search" role="search" action="/ara" method="get">' in html
    assert 'data-api="/api/servisler"' in html
    assert 'role="combobox"' in html and 'aria-controls="arama-onerileri"' in html
    assert re.search(r'href="/zamlar"><svg.*?</svg>Son zamlar</a>', html)
    assert re.search(r'href="/karsilastir"><svg.*?</svg>Karşılaştır</a>', html)
    assert 'aria-current="page"><svg' not in html  # ana sayfada menüde seçili sayfa yok
    assert "js/search.js" in html


def test_header_marks_current_page(client: TestClient, seeded: Session):
    assert re.search(r'href="/zamlar" aria-current="page"><svg.*?</svg>Son zamlar</a>', client.get("/zamlar").text)
    compare = client.get("/karsilastir").text
    assert re.search(r'href="/karsilastir" aria-current="page"><svg.*?</svg>Karşılaştır</a>', compare)
    assert re.search(r'href="/zamlar"><svg.*?</svg>Son zamlar</a>', compare)


def test_search_script_uses_text_content(client: TestClient):
    js = client.get("/static/js/search.js").text
    assert "innerHTML" not in js
    assert "textContent" in js


def test_search_fold_rules_match_javascript(client: TestClient):
    """Python ve JS aynı harf dönüşümlerini kullanmalı."""
    js = client.get("/static/js/search.js").text
    for src, dst in zip("çğıöşüâîû", "cgiosuaiu"):
        assert f'"{src}": "{dst}"' in js
