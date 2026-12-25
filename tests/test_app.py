"""Uygulamanın temel uçları."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import get_db
from app.main import app


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_home_page(client: TestClient):
    res = client.get("/")
    assert res.status_code == 200
    assert "Platform Abonelikleri" in res.text


def test_health_reports_database(client: TestClient):
    res = client.get("/saglik")
    assert res.status_code == 200
    assert res.json() == {"durum": "ok", "veritabani": "bağlı"}


def test_json_responses_declare_utf8(client: TestClient):
    # Safari charset olmadan "bağlı" kelimesini "baÄŸlÄ±" gösteriyordu
    res = client.get("/saglik")
    assert res.headers["content-type"] == "application/json; charset=utf-8"
    assert "bağlı".encode() in res.content


def test_api_docs_are_disabled(client: TestClient):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
