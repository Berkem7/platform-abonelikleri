"""Popülerlik sırası, servis grupları ve marka logoları."""

import json
import struct
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import get_db
from app.logos import LOGO_DIR, logo_url
from app.main import app
from app.services.popularity import OVERALL, POPULAR, category_key, overall_key
from scripts.seed import DEFAULT_SEED_PATH
from tests.factories import make_category, make_plan, make_service


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


SEED = json.loads(DEFAULT_SEED_PATH.read_text(encoding="utf-8"))


def seed_slugs() -> dict[str, set[str]]:
    slugs = {c["slug"]: {s["slug"] for s in c["servisler"]} for c in SEED["kategoriler"]}
    for c in SEED["kategoriler"]:
        for s in c["servisler"]:
            for extra in s.get("ek_kategoriler", []):
                slugs[extra].add(s["slug"])
    return slugs


def test_popularity_list_matches_services():
    # Unutulan servis sona düşer, yanlış yazılan slug hiç işe yaramaz: ikisi de burada yakalanır
    assert {c: set(s) for c, s in POPULAR.items()} == seed_slugs()
    assert all(len(set(s)) == len(s) for s in POPULAR.values())


def test_ai_starts_with_the_most_popular():
    assert POPULAR["yapay-zeka"][:3] == ("claude", "chatgpt", "google-ai")


def test_every_listed_service_has_a_logo():
    hidden = {"apple-tv-plus", "apple-one", "nintendo-switch-online", "google-play-pass", "discord-nitro", "x-premium"}
    wanted = {slug for slugs in POPULAR.values() for slug in slugs} - hidden
    assert {slug for slug in wanted if logo_url(slug) is None} == set()


def test_logo_files_are_small_square_pngs():
    files = list(LOGO_DIR.iterdir())
    assert len(files) >= 66
    for path in files:
        data = path.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n", path.name
        assert struct.unpack(">II", data[16:24]) == (128, 128), path.name
        assert len(data) < 60_000, path.name


def test_overall_list_has_every_service_once():
    assert len(OVERALL) == len(set(OVERALL))
    assert set(OVERALL) == {slug for slugs in POPULAR.values() for slug in slugs}


def test_unknown_service_goes_last_and_keeps_initials(db, client):
    category = make_category(db, "Yapay Zekâ")
    category.slug = "yapay-zeka"
    new = make_service(db, "Aaa Yeni", category=category, slug="aaa-yeni", initials="AY")
    poe = make_service(db, "Poe", category=category, slug="poe")
    claude = make_service(db, "Claude", category=category, slug="claude")
    for service in (new, poe, claude):
        make_plan(db, service)
        make_plan(db, service, name="Pro")
    db.flush()
    assert sorted((new, poe, claude), key=lambda s: category_key(s, "yapay-zeka")) == [claude, poe, new]
    assert sorted((new, poe, claude), key=overall_key) == [claude, poe, new]

    html = client.get("/kategori/yapay-zeka").text
    panels = html[html.index('<section class="service-panel') : html.rindex("</section>")]
    assert panels.index("Claude") < panels.index("Poe") < panels.index("Aaa Yeni")
    assert panels.count('<section class="service-panel') == 3  # her servis kendi kutusunda
    assert "/static/logos/claude.png" in panels
    assert ">AY</span>" in panels and "logos/aaa-yeni" not in panels


def test_logos_are_served_and_listed_for_search(db, client):
    make_service(db, "Claude", slug="claude")
    make_service(db, "Yeni", slug="yeni-servis")
    db.flush()
    rows = {s["slug"]: s["logo"] for s in client.get("/api/servisler").json()["servisler"]}
    assert rows["claude"].startswith("/static/logos/claude.png?v=") and rows["yeni-servis"] is None
    response = client.get(rows["claude"])
    assert response.status_code == 200 and response.headers["content-type"] == "image/png"
