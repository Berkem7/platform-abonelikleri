"""Fiyat bildirimi: form, ekran görüntüsü temizliği, admin'e haber, ekstra kontrol, silme."""

import re
import struct
import zlib
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db import get_db
from app.email.sender import memory_outbox
from app.main import app
from app.models import CheckRun, UserReport
from app.models.base import utcnow
from app.models.enums import CheckTrigger, ContactTopic
from app.ratelimit import limiter
from app.routers import reports as routes
from app.services import reports
from app.services.images import MAX_BYTES, ImageRejected, clean_image
from tests.factories import make_service
from tests.test_admin import admin, clock, login, totp_key  # noqa: F401 — admin girişi için fixture'lar
from tests.test_fetchers import FakeSite, fixture

MESSAGE = "Aylık paket uygulamada 129,99 görünüyor"


def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


PNG = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + chunk(b"tEXt", b"Author\0GIZLI")
       + chunk(b"eXIf", b"GIZLI konum") + chunk(b"IDAT", zlib.compress(b"\0\xff\0\0")) + chunk(b"IEND", b""))


def seg(marker: int, data: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(data) + 2) + data


SCAN = b"\x12\xff\x00\x34\xff\xd0\x56"  # kaçışlı FF ve yeniden başlatma işareti
JPEG = (b"\xff\xd8" + seg(0xE0, b"JFIF\0\1\1\0\0\1\0\1\0\0") + seg(0xE1, b"Exif\0\0GIZLI konum") + seg(0xFE, b"GIZLI")
        + seg(0xDB, b"\0" * 65) + seg(0xDA, b"\1\1\0\0\x3f\0") + SCAN + seg(0xC4, b"\0" * 20) + seg(0xDA, b"\1\1\0\0\x3f\0") + SCAN
        + b"\xff\xd9")


@pytest.fixture
def follow_ups(monkeypatch) -> list[int]:
    calls: list[int] = []
    monkeypatch.setattr(routes, "follow_up", calls.append)  # gerçek veritabanı ve site kullanılmasın
    return calls


@pytest.fixture
def uploads(monkeypatch, tmp_path):
    monkeypatch.setattr(reports, "UPLOAD_DIR", tmp_path / "uploads")
    return tmp_path / "uploads"


@pytest.fixture
def client(db: Session, monkeypatch, follow_ups, uploads) -> Iterator[TestClient]:
    monkeypatch.setattr(get_settings(), "session_cookie_secure", True)
    app.dependency_overrides[get_db] = lambda: db
    limiter.reset()
    with TestClient(app, base_url="https://testserver") as c:
        yield c
    limiter.reset()
    app.dependency_overrides.clear()


def submit(client, files=None, **data):
    limiter.reset()
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/bildir").text)[1]
    return client.post("/bildir", data={"servis": "spotify", "mesaj": MESSAGE, "csrf_token": csrf} | data,
                       files=files or {"ekran": ("", b"")})


# ---------- Görüntü ----------


@pytest.mark.parametrize("data, suffix", [(PNG, ".png"), (JPEG, ".jpg")])
def test_metadata_and_trailing_data_are_removed(data, suffix):
    clean, ext = clean_image(data + b"GIZLI ek dosya")
    assert ext == suffix and b"GIZLI" not in clean and len(clean) < len(data)
    assert clean_image(clean) == (clean, suffix)
    if suffix == ".jpg":
        assert clean.count(SCAN) == 2 and b"JFIF" in clean


@pytest.mark.parametrize("data", [
    b"", b"<svg onload=alert(1)>", b"GIF89a", b"%PDF-1.7", b"MZ" + PNG, PNG[:-20], PNG[:20] + b"\7" + PNG[21:],  # sağlama tutmuyor
    b"\x89PNG\r\n\x1a\n", JPEG[:40], b"\xff\xd8\xff\xd9", b"\xff\xd8\xff" + b"\xff" * 50, b"\0" * (MAX_BYTES + 1),
])
def test_other_or_broken_files_are_rejected(data):
    with pytest.raises(ImageRejected):
        clean_image(data)


# ---------- Form ----------


def test_report_is_saved_with_clean_private_screenshot(client, db, follow_ups, uploads):
    make_service(db, "Spotify", slug="spotify")
    res = submit(client, files={"ekran": ("../../kotu.php", PNG, "text/html")})
    assert res.status_code == 200 and "aldık" in res.text
    report = db.scalars(select(UserReport)).one()
    assert report.message == MESSAGE and follow_ups == [report.id]
    assert re.fullmatch(r"[0-9a-f]{32}\.png", report.screenshot_path)
    [saved] = uploads.iterdir()
    assert b"GIZLI" not in saved.read_bytes() and saved.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("kwargs, status, text", [
    ({"mesaj": "kısa"}, 400, "karakter arasında"),
    ({"mesaj": "x" * 1001}, 400, "karakter arasında"),
    ({"servis": "yok"}, 400, "Listeden bir servis"),
    ({"csrf_token": "yanlis"}, 403, "tekrar gönderin"),
    ({"files": {"ekran": ("a.png", b"<html>")}}, 400, "Sadece PNG veya JPG"),
    ({"files": {"ekran": ("a.png", b"\0" * (MAX_BYTES + 200_000))}}, 413, "5 MB"),
    ({"website": "http://spam"}, 200, "aldık"),
])
def test_bad_reports_are_not_saved(client, db, follow_ups, uploads, kwargs, status, text):
    make_service(db, "Spotify", slug="spotify")
    db.commit()
    res = submit(client, **kwargs)
    assert res.status_code == status and text in res.text
    assert db.scalars(select(UserReport)).all() == [] and follow_ups == [] and not uploads.exists()


def test_oversized_forms_are_refused_everywhere(client):
    big = {"eposta": "x" * 70_000}
    for path in ("/alarm", "/yonetim/giris"):
        res = client.post(path, data=big)
        assert res.status_code == 413 and res.headers["x-frame-options"] == "DENY"
    chunked = client.post("/alarm", content=iter([b"a=1"]), headers={"content-type": "application/x-www-form-urlencoded"})
    assert chunked.status_code == 413
    assert client.post("/bildir", content=iter([b"a=1"])).status_code == 413


def test_report_limits(client, db, monkeypatch):
    make_service(db, "Spotify", slug="spotify")
    db.commit()
    monkeypatch.setattr(reports, "MAX_OPEN", 1)
    assert submit(client).status_code == 200
    assert "yeni bildirim alamıyoruz" in submit(client).text
    codes = [client.post("/bildir", data={"mesaj": "x"}).status_code for _ in range(4)]
    assert codes[-1] == 429


# ---------- Sonrası ----------


def test_admin_is_told_and_official_page_checked_once(db, connection, engine, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_notify_email", "admin@example.com")
    memory_outbox().clear()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    from scripts.seed import DEFAULT_SEED_PATH, load_seed, run_seed
    from app.models import Service

    run_seed(db, load_seed(DEFAULT_SEED_PATH))
    service = db.scalars(select(Service).where(Service.slug == "icloud-plus")).one()
    ids = [reports.save_report(db, service, MESSAGE, None, utcnow()).id for _ in range(2)]
    db.commit()
    for report_id in ids:
        reports.follow_up(factory, engine, report_id, lambda: FakeSite([(200, fixture("icloud_plus.html"))]).client([]))
    db.expire_all()
    [run] = db.scalars(select(CheckRun)).all()  # ikinci bildirimde site yeniden istenmez
    assert run.trigger == CheckTrigger.USER_REPORT
    mails = [m for m in memory_outbox() if m.subject.startswith("[Bildirim]")]
    assert len(mails) == 2 and MESSAGE in mails[0].body and "/yonetim/bildirimler" in mails[0].body
    memory_outbox().clear()


def test_admin_sees_and_closes_report(client, db, admin, clock, uploads):  # noqa: F811
    make_service(db, "Spotify", slug="spotify")
    submit(client, files={"ekran": ("a.png", PNG)}, mesaj="<script>alert(1)</script> fiyat")
    report = db.scalars(select(UserReport)).one()
    shot = f"/yonetim/bildirimler/{report.id}/ekran"
    assert client.get(shot, follow_redirects=False).status_code == 303  # girişsiz görülmez

    csrf = login(client, admin[1], clock)
    page = client.get("/yonetim/bildirimler").text
    assert "&lt;script&gt;" in page and "<script>alert" not in page
    image = client.get(shot)
    assert image.headers["content-type"] == "image/png" and "sandbox" in image.headers["content-security-policy"]
    client.post(f"/yonetim/bildirimler/{report.id}/kapat", data={"csrf_token": csrf})
    db.expire_all()
    assert report.handled_at and report.screenshot_path is None and list(uploads.iterdir()) == []
    assert client.get(shot).status_code == 404

    reports.purge_handled(db, report.handled_at + timedelta(days=89))
    assert db.scalars(select(UserReport)).all()
    reports.purge_handled(db, report.handled_at + timedelta(days=90))
    db.flush()
    assert db.scalars(select(UserReport)).all() == []


def test_screenshot_path_cannot_leave_folder(db, uploads):
    uploads.mkdir()
    (uploads.parent / "gizli.txt").write_text("x")
    assert reports.screenshot_file(UserReport(screenshot_path="../gizli.txt")) is None


# ---------- Listede olmayan abonelik ----------


def submit_missing(client, **data):
    limiter.reset()
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/eksik-abonelik").text)[1]
    return client.post("/eksik-abonelik", data={"ad": "Örnek TV", "mesaj": "", "csrf_token": csrf} | data)


def test_missing_subscription_is_saved_and_mailed(client, db, connection, engine, follow_ups, monkeypatch):
    res = submit_missing(client, ad="  Örnek\r\nTV ", mesaj="Aile paketi")
    assert res.status_code == 200 and "aldık" in res.text and "@" not in res.text
    report = db.scalars(select(UserReport)).one()
    assert (report.service_id, report.missing_name, report.message) == (None, "Örnek TV", "Aile paketi")
    assert follow_ups == [report.id]

    monkeypatch.setattr(get_settings(), "admin_notify_email", "admin@example.com")
    memory_outbox().clear()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    reports.follow_up(factory, engine, report.id, lambda: pytest.fail("site istenmemeli"))
    [mail] = memory_outbox()
    assert (mail.to, mail.subject) == ("admin@example.com", "[Eksik abonelik] Örnek TV")
    assert "Aile paketi" in mail.body and "/yonetim/bildirimler" in mail.body
    memory_outbox().clear()


@pytest.mark.parametrize("data, status, text", [
    ({"ad": ""}, 400, "adını yazın"),
    ({"ad": "--"}, 400, "adını yazın"),
    ({"ad": "x" * 81}, 400, "adını yazın"),
    ({"mesaj": "x" * 1001}, 400, "en fazla 1000"),
    ({"csrf_token": "yanlis"}, 403, "tekrar gönderin"),
    ({"website": "http://spam"}, 200, "aldık"),
])
def test_bad_missing_reports_are_not_saved(client, db, follow_ups, data, status, text):
    res = submit_missing(client, **data)
    assert res.status_code == status and text in res.text
    assert db.scalars(select(UserReport)).all() == [] and follow_ups == []


def test_missing_form_limits_and_prefill(client, db, monkeypatch):
    page = client.get("/eksik-abonelik", params={"ad": '"><script>x'})
    assert 'value="&#34;&gt;&lt;script&gt;x"' in page.text and page.headers["cache-control"] == "no-store"
    monkeypatch.setattr(reports, "MAX_OPEN", 0)
    assert "yeni bildirim alamıyoruz" in submit_missing(client).text
    assert [client.post("/eksik-abonelik", data={"ad": "x"}).status_code for _ in range(4)][-1] == 429


def test_admin_sees_missing_subscription(client, db, admin, clock):  # noqa: F811
    submit_missing(client, ad="<b>Örnek</b>")
    csrf = login(client, admin[1], clock)
    assert "Listede yok: &lt;b&gt;Örnek" in client.get("/yonetim/bildirimler").text
    report = db.scalars(select(UserReport)).one()
    client.post(f"/yonetim/bildirimler/{report.id}/kapat", data={"csrf_token": csrf})
    assert "<strong>Listede yok: &lt;b&gt;" in client.get("/yonetim/bildirimler").text


def test_missing_form_is_linked(client, db):
    page = client.get("/aboneliklerim").text
    assert page.count('href="/eksik-abonelik" data-eksik') == 2
    assert "/eksik-abonelik</loc>" in client.get("/sitemap.xml").text
    category = make_service(db, "Spotify", slug="spotify").category
    db.flush()
    for query in ("", "?kanal=web"):  # kanal filtresi boş çıksa da görünür
        page = client.get(f"/kategori/{category.slug}{query}").text
        assert '<a class="ask-pill" href="/eksik-abonelik">' in page


def test_small_file_with_a_giant_image_is_refused():
    """Birkaç KB'lık dosya açılınca bilgisayarı kilitleyecek kadar büyük görüntü olabilir."""
    giant = PNG.replace(chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)),
                        chunk(b"IHDR", struct.pack(">IIBBBBB", 60_000, 60_000, 8, 2, 0, 0, 0)))
    sof = seg(0xC0, b"\x08" + struct.pack(">HH", 60_000, 60_000) + b"\1\1\x11\0")
    fine = seg(0xC0, b"\x08" + struct.pack(">HH", 1170, 2532) + b"\1\1\x11\0")
    for data in (giant, JPEG.replace(seg(0xDB, b"\0" * 65), sof, 1)):
        with pytest.raises(ImageRejected, match="çok büyük"):
            clean_image(data)
    assert clean_image(JPEG.replace(seg(0xDB, b"\0" * 65), fine, 1))[1] == ".jpg"


# ---------- Bize ulaşın ----------


def submit_contact(client, **data):
    limiter.reset()
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/bize-ulasin").text)[1]
    return client.post("/bize-ulasin", data={"konu": "oneri", "servis": "", "mesaj": "Koyu tema çok güzel olmuş", "csrf_token": csrf} | data)


def test_contact_page_lists_topics_and_hides_mail(client, db):
    make_service(db, "Spotify", slug="spotify")
    page = client.get("/bize-ulasin")
    assert page.headers["cache-control"] == "no-store" and "@" not in page.text
    for topic in ContactTopic:
        assert f'<option value="{topic.value}">{topic.label}</option>' in page.text
    assert '<option value="spotify">Spotify</option>' in page.text
    assert "/bize-ulasin</loc>" in client.get("/sitemap.xml").text


@pytest.mark.parametrize("data, subject, checked", [
    ({"konu": "oneri"}, "[Bize ulaşın] Bir önerim var", False),
    ({"konu": "sorun", "servis": "icloud-plus"}, "[Bize ulaşın] Sitede bir sorun var: iCloud+", False),
    ({"konu": "zam", "servis": "icloud-plus"}, "[Bildirim] iCloud+ fiyatı yanlış olabilir", True),
])
def test_contact_message_is_mailed(client, db, connection, engine, follow_ups, monkeypatch, data, subject, checked):
    from scripts.seed import DEFAULT_SEED_PATH, load_seed, run_seed

    run_seed(db, load_seed(DEFAULT_SEED_PATH))
    db.commit()
    res = submit_contact(client, **data)
    assert res.status_code == 200 and "mesajınızı aldık" in res.text and "@" not in res.text
    report = db.scalars(select(UserReport)).one()
    assert report.topic == data["konu"] and follow_ups == [report.id]

    monkeypatch.setattr(get_settings(), "admin_notify_email", "admin@example.com")
    memory_outbox().clear()
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    site = (lambda: FakeSite([(200, fixture("icloud_plus.html"))]).client([])) if checked else (lambda: pytest.fail("site istenmemeli"))
    reports.follow_up(factory, engine, report.id, site)
    mail = memory_outbox()[0]
    assert (mail.to, mail.subject) == ("admin@example.com", subject)
    assert f"Konu: {report.topic.label}" in mail.body and "Koyu tema çok güzel olmuş" in mail.body
    db.expire_all()
    assert len(db.scalars(select(CheckRun)).all()) == checked
    memory_outbox().clear()


@pytest.mark.parametrize("data, status, text", [
    ({"konu": ""}, 400, "bir konu seçin"),
    ({"konu": "baska"}, 400, "bir konu seçin"),
    ({"konu": "yanlis-fiyat"}, 400, "Hangi servis olduğunu"),
    ({"servis": "yok"}, 400, "Hangi servis olduğunu"),
    ({"mesaj": "kısa"}, 400, "karakter arasında"),
    ({"mesaj": "x" * 1001}, 400, "karakter arasında"),
    ({"csrf_token": "yanlis"}, 403, "tekrar gönderin"),
    ({"website": "http://spam"}, 200, "aldık"),
])
def test_bad_contact_messages_are_not_saved(client, db, follow_ups, data, status, text):
    res = submit_contact(client, **data)
    assert res.status_code == status and text in res.text
    assert db.scalars(select(UserReport)).all() == [] and follow_ups == []


def test_contact_keeps_typed_text_and_has_limits(client, db, monkeypatch):
    page = submit_contact(client, konu="", mesaj='"><script>x yazdım')
    assert "&lt;script&gt;x yazdım</textarea>" in page.text
    assert '<option value="oneri" selected>' in submit_contact(client, mesaj="kısa").text
    monkeypatch.setattr(reports, "MAX_OPEN", 0)
    assert "yeni mesaj alamıyoruz" in submit_contact(client).text
    assert [client.post("/bize-ulasin", data={"konu": "x"}).status_code for _ in range(4)][-1] == 429


def test_admin_sees_contact_topic(client, db, admin, clock):  # noqa: F811
    submit_contact(client, mesaj="<b>Merhaba</b> önerim var")
    login(client, admin[1], clock)
    page = client.get("/yonetim/bildirimler").text
    assert "Bir önerim var" in page and "&lt;b&gt;Merhaba" in page
