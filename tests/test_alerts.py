"""Fiyat alarmı: form, doğrulama, bildirim, kapatma, veri silme ve haftalık hatırlatma."""

import logging
import re
import smtplib
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db import get_db
from app.email.sender import EmailError, EmailMessage, GmailBackend, RecipientRefusedError, memory_outbox
from app.main import app
from app.models import AlertDelivery, AlertSubscription, AlertToken, JobMark, PricePoint
from app.models.enums import Channel, CheckMode, Period, PriceStatus, SourceType
from app.ratelimit import limiter
from app.routers import alerts as routes
from app.scheduler.due import DueRunner
from app.scheduler.jobs import run_mail_jobs
from app.schemas.admin import ApproveForm, PriceForm
from app.services import alerts, manual_reminder, review
from app.services.admin_warnings import admin_warnings
from tests.factories import add_price, make_plan, make_service

T = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
WHO = "ayse@example.com"


@pytest.fixture
def outbox() -> Iterator[list[EmailMessage]]:
    memory_outbox().clear()
    yield memory_outbox()
    memory_outbox().clear()


@pytest.fixture
def clock(monkeypatch):
    state = {"now": T}
    monkeypatch.setattr(routes, "now", lambda: state["now"])
    return state


@pytest.fixture
def client(db: Session, monkeypatch, clock) -> Iterator[TestClient]:
    monkeypatch.setattr(get_settings(), "session_cookie_secure", True)
    app.dependency_overrides[get_db] = lambda: db
    limiter.reset()
    with TestClient(app, base_url="https://testserver") as c:
        yield c
    limiter.reset()
    app.dependency_overrides.clear()


@pytest.fixture
def factory(connection):
    return sessionmaker(bind=connection, join_transaction_mode="create_savepoint")


@pytest.fixture
def spotify(db: Session):
    return make_service(db, "Spotify", slug="spotify")


def submit(client, slug="spotify", email=WHO, **data):
    limiter.reset()
    html = client.get("/alarm").text
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', html)[1]
    return client.post("/alarm", data={"servis": slug, "eposta": email, "onay": "1", "csrf_token": csrf} | data)


def path_in(mail: EmailMessage, action: str) -> str:
    return re.search(rf"(/alarm/{action}/\S+)", mail.body)[1]


def count(db: Session, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


def subscribe(db: Session, service, email=WHO) -> AlertSubscription:
    sub = AlertSubscription(email=email, service=service, confirmed_at=T, created_at=T)
    db.add(sub)
    db.flush()
    return sub


def pending(db: Session, plan, amount: str) -> PricePoint:
    point = add_price(db, plan, amount, None, status=PriceStatus.PENDING)
    point.observed_at = T
    db.flush()
    return point


def approve(db: Session, plan, amount: str, day=date(2026, 12, 20), now=T) -> PricePoint:
    return review.approve(db, pending(db, plan, amount), "admin@example.com", ApproveForm(effective_from=day), now)


# ---------- Kayıt ve doğrulama ----------


def test_alarm_starts_only_after_button_on_mailed_page(client, db, spotify, outbox):
    res = submit(client)
    assert res.status_code == 200 and "E-postanızı kontrol edin" in res.text
    [mail] = outbox
    assert mail.to == WHO and "Spotify" in mail.subject
    sub = db.scalars(select(AlertSubscription)).one()
    assert sub.confirmed_at is None

    link = path_in(mail, "onay")
    assert link.rsplit("/", 1)[1] not in {t.token_hash for t in db.scalars(select(AlertToken))}  # sadece özet saklanır
    page = client.get(link)
    assert "Alarmı aç" in page.text and page.headers["cache-control"] == "no-store"
    db.expire_all()
    assert sub.confirmed_at is None  # posta programı linki kendisi açarsa alarm kurulmaz

    assert "Alarm açıldı" in client.post(link).text
    db.expire_all()
    assert sub.confirmed_at == T
    assert client.post(link).status_code == 404  # tek kullanımlık


def test_confirm_link_expires_and_unconfirmed_record_is_deleted(client, db, spotify, outbox, clock):
    submit(client)
    clock["now"] = T + timedelta(hours=48)
    assert client.post(path_in(outbox[0], "onay")).status_code == 404
    alerts.purge_expired(db, clock["now"])
    assert count(db, AlertSubscription) == count(db, AlertToken) == 0


@pytest.mark.parametrize("data, text", [
    ({"onay": ""}, "onay kutusunu"),
    ({"eposta": "ayse@"}, "Geçerli bir e-posta"),
    ({"eposta": "a@b.com\nBcc: x@y.com"}, "Geçerli bir e-posta"),
    ({"servis": "yok"}, "Listeden bir servis"),
])
def test_invalid_form_is_rejected(client, db, spotify, outbox, data, text):
    res = submit(client, **data)
    assert res.status_code == 400 and text in res.text
    assert outbox == [] and count(db, AlertSubscription) == 0


def test_email_is_normalized():
    assert alerts.normalize_email("  Ayse.K+zam@Example.COM ") == "ayse.k+zam@example.com"
    for bad in ("", "a", "a@b", "a..b@c.com", ".a@c.com", "a@-c.com", "a b@c.com", "ayşe@c.com", "a@c.com,b@c.com", "x" * 65 + "@c.com"):
        assert alerts.normalize_email(bad) is None, bad


def test_csrf_origin_and_honeypot(client, db, spotify, outbox):
    assert submit(client, csrf_token="yanlis").status_code == 403
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/alarm").text)[1]
    form = {"servis": "spotify", "eposta": WHO, "onay": "1", "csrf_token": csrf}
    assert client.post("/alarm", data=form, headers={"origin": "https://kotu.example"}).status_code == 403
    assert submit(client, website="http://spam").status_code == 200  # bota aynı cevap
    assert outbox == [] and count(db, AlertSubscription) == 0


def test_form_is_rate_limited(client, spotify, outbox):
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/alarm").text)[1]
    codes = [client.post("/alarm", data={"csrf_token": csrf}).status_code for _ in range(6)]
    assert codes == [400] * 5 + [429]
    page = client.post("/alarm").text
    assert "Çok fazla deneme" in page and "Yönetim" not in page


def test_response_does_not_reveal_existing_alarm(client, db, spotify, outbox):
    new = submit(client, email="yeni@example.com").text
    subscribe(db, spotify)
    assert submit(client).text == new
    assert "zaten açık" in outbox[1].subject and path_in(outbox[1], "kapat") and path_in(outbox[1], "sil")
    submit(client)
    assert len(outbox) == 2  # aynı gün tekrar gitmez


def test_one_address_cannot_be_flooded(client, db, outbox, clock):
    for i in range(8):
        make_service(db, f"S{i}", slug=f"s{i}")
        submit(client, slug=f"s{i}")
        submit(client, slug=f"s{i}")  # 10 dakika dolmadan aynı alarm
    assert len(outbox) == alerts.MAX_CONFIRM_MAILS_PER_DAY
    clock["now"] = T + timedelta(days=1, minutes=1)
    submit(client, slug="s0")
    assert len(outbox) == alerts.MAX_CONFIRM_MAILS_PER_DAY + 1


def test_site_cannot_be_used_for_mass_mail(client, db, spotify, outbox, monkeypatch):
    monkeypatch.setattr(alerts, "MAX_CONFIRM_MAILS_TOTAL", 3)
    db.commit()
    results = [submit(client, email=f"kisi{i}@example.com") for i in range(5)]
    assert [r.status_code for r in results] == [200, 200, 200, 503, 503] and len(outbox) == 3
    assert "yarın tekrar deneyin" in results[-1].text


def test_unsent_confirmation_is_reported_and_can_be_retried(client, db, spotify, outbox, monkeypatch):
    db.commit()  # hatada yapılan geri alma test verisini silmesin
    with monkeypatch.context() as m:
        m.setattr(alerts, "send_email", lambda *a: (_ for _ in ()).throw(EmailError("yok")))
        res = submit(client)
        assert res.status_code == 503 and "gönderilemedi" in res.text
    submit(client)
    assert len(outbox) == 1


def test_address_can_follow_at_most_30_services(client, db, spotify, outbox):
    for i in range(alerts.MAX_SERVICES):
        subscribe(db, make_service(db, f"S{i}"))
    submit(client)
    assert client.post(path_in(outbox[0], "onay")).status_code == 409


# ---------- Kapatma ve silme ----------


def test_unsubscribe_and_delete_all(client, db, spotify, outbox):
    netflix, tod = make_service(db, "Netflix", slug="netflix"), make_service(db, "TOD", slug="tod")
    subs = [subscribe(db, s) for s in (spotify, netflix, tod)]
    other = subscribe(db, spotify, "baska@example.com")
    for slug in ("spotify", "netflix"):
        submit(client, slug=slug)
    close, wipe = path_in(outbox[0], "kapat"), path_in(outbox[0], "sil")

    assert "Spotify alarmı kapatılsın mı" in client.get(close).text
    assert count(db, AlertSubscription) == len(subs) + 1  # sayfayı açmak kapatmaz
    assert "Alarm kapatıldı" in client.post(close).text
    assert client.post(close).status_code == 404

    assert "Tüm verileriniz silinsin mi" in client.get(wipe).text  # kapatılan alarmın e-postasındaki link de çalışır
    assert "Verileriniz silindi" in client.post(wipe).text
    assert [s.id for s in db.scalars(select(AlertSubscription))] == [other.id]
    assert count(db, AlertToken) == 0


def test_closing_last_alarm_forgets_the_address(client, db, spotify, outbox):
    subscribe(db, spotify)
    submit(client)
    client.post(path_in(outbox[0], "kapat"))
    assert count(db, AlertSubscription) == count(db, AlertToken) == 0


def test_token_works_only_for_its_own_action_and_origin(client, db, spotify, outbox):
    subscribe(db, spotify)
    submit(client)
    close = path_in(outbox[0], "kapat")
    assert client.post(close.replace("/kapat/", "/sil/")).status_code == 404
    assert client.post(close, headers={"origin": "https://kotu.example"}).status_code == 404
    assert count(db, AlertSubscription) == 1


def test_access_log_hides_token():
    record = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:1", "GET", "/alarm/kapat/gizli-Anahtar_1?x=1", "1.1", 200), None)
    assert routes.HideAlertTokens().filter(record)
    assert "gizli" not in record.getMessage() and "/alarm/kapat/***" in record.getMessage()


# ---------- Bildirim ----------


def test_approved_increase_is_mailed_once_with_all_plans(client, db, spotify, outbox, factory):
    solo, family = make_plan(db, spotify, "Bireysel"), make_plan(db, spotify, "Aile", Period.YEARLY, Channel.APP_STORE)
    add_price(db, solo, "100", date(2026, 1, 1))
    add_price(db, family, "200", date(2026, 1, 1))
    subscribe(db, spotify)
    db.add(AlertSubscription(email="onaysiz@example.com", service=spotify, created_at=T))
    subscribe(db, make_service(db, "Netflix"), "netflixci@example.com")
    approve(db, solo, "125")
    approve(db, family, "250", now=T + timedelta(minutes=5))
    db.commit()

    assert alerts.send_due_alerts(factory, T + timedelta(minutes=12)) and outbox == []  # admin onaylamayı bitirsin
    assert alerts.send_due_alerts(factory, T + timedelta(minutes=16))
    [mail] = outbox
    assert mail.to == WHO and mail.subject == "Spotify zamlandı"
    assert "Bireysel · Aylık: 100,00 ₺ → 125,00 ₺ (+%25,0)" in mail.body
    assert "Aile · Yıllık · App Store: 200,00 ₺ → 250,00 ₺" in mail.body
    assert "20 Ara 2026" in mail.body and "https://example.com/tr" in mail.body
    alerts.send_due_alerts(factory, T + timedelta(hours=2))
    assert len(outbox) == 1
    assert "Alarm kapatıldı" in client.post(path_in(mail, "kapat")).text


def test_corrected_price_is_mailed_as_single_change(db, spotify, outbox, factory):
    plan = make_plan(db, spotify)
    add_price(db, plan, "100", date(2026, 1, 1))
    subscribe(db, spotify)
    approve(db, plan, "150")
    form = PriceForm(amount="125", effective_from=date(2026, 12, 21), source_type=SourceType.OFFICIAL_PAGE,
                     source_url="https://example.com/tr", confirm_unusual=True)
    review.add_manual_price(db, plan, "admin@example.com", form, T)
    db.commit()
    alerts.send_due_alerts(factory, T + timedelta(minutes=11))
    [mail] = outbox
    assert "100,00 ₺ → 125,00 ₺" in mail.body and "150" not in mail.body


def test_correction_after_mail_is_not_called_a_price_drop(db, spotify, outbox, factory):
    plan = make_plan(db, spotify)
    add_price(db, plan, "100", date(2026, 1, 1))
    subscribe(db, spotify)
    approve(db, plan, "150")
    db.commit()
    alerts.send_due_alerts(factory, T + timedelta(minutes=11))
    form = PriceForm(amount="125", effective_from=date(2026, 12, 20), source_url="https://example.com/tr", confirm_unusual=True)
    review.add_manual_price(db, plan, "admin@example.com", form, T + timedelta(hours=1))
    db.commit()
    alerts.send_due_alerts(factory, T + timedelta(hours=2))
    assert [m.subject for m in outbox] == ["Spotify zamlandı", "Spotify için fiyat düzeltmesi"]


def test_mistyped_price_needs_second_confirmation(db, spotify):
    plan = make_plan(db, spotify)
    add_price(db, plan, "249.90", date(2026, 1, 1))
    subscribe(db, spotify)

    def add(amount, day=date(2026, 12, 20), **kw):
        form = PriceForm(amount=amount, effective_from=day, source_url="https://example.com/tr", **kw)
        return review.add_manual_price(db, plan, "admin@example.com", form, T)

    for typo in ("2499", "24.99"):
        with pytest.raises(review.UnusualChange, match="Doğruysa"):
            add(typo)
    assert count(db, AlertDelivery) == 0
    add("100", date(2025, 1, 1))  # geçmişe eklenen fiyat yayındakini değiştirmez
    add("299.90")  # olağan zam
    add("600", date(2026, 12, 21), confirm_unusual=True)
    assert count(db, AlertDelivery) == 2


def test_mail_survives_mac_being_off_for_weeks(db, spotify, outbox, factory):
    plan = make_plan(db, spotify)
    add_price(db, plan, "100", date(2026, 1, 1))
    subscribe(db, spotify)
    approve(db, plan, "125")
    db.commit()
    later = T + timedelta(days=20)
    assert alerts.stuck_alerts(db, later) == 1 and "gönderilemedi" in " ".join(admin_warnings(db, later))
    alerts.send_due_alerts(factory, later)
    db.expire_all()
    assert len(outbox) == 1 and alerts.stuck_alerts(db, later) == 0


def test_what_is_not_mailed(db, spotify):
    plan = make_plan(db, spotify)
    subscribe(db, spotify)
    approve(db, plan, "100", date(2026, 6, 1))  # ilk fiyat
    approve(db, plan, "80", date(2026, 1, 1))  # geçmişe eklenen fiyat
    approve(db, plan, "100", date(2026, 12, 1))  # aynı tutar
    review.reject(db, pending(db, plan, "500"), "admin@example.com", None, T)
    assert count(db, AlertDelivery) == 0
    approve(db, plan, "90", date(2026, 12, 2))  # indirim bildirilir
    assert count(db, AlertDelivery) == 1


def test_failed_mail_is_retried_and_bad_address_dropped(db, spotify, outbox, factory, monkeypatch):
    plan = make_plan(db, spotify)
    add_price(db, plan, "100", date(2026, 1, 1))
    subscribe(db, spotify, "yok@example.com")
    subscribe(db, spotify)
    approve(db, plan, "125")
    db.commit()
    later = T + timedelta(hours=1)

    def broken(to, *a):
        raise RecipientRefusedError("yok") if to.startswith("yok@") else EmailError("bağlantı")

    with monkeypatch.context() as m:
        m.setattr(alerts, "send_email", broken)
        assert not alerts.send_due_alerts(factory, later)
    assert alerts.send_due_alerts(factory, later)
    assert [m.to for m in outbox] == [WHO]


def test_gmail_refused_recipient_is_a_separate_error():
    class Smtp:
        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *a): ...
        def login(self, *a): ...
        def send_message(self, *a): raise smtplib.SMTPRecipientsRefused({WHO: (550, b"yok")})

    with pytest.raises(RecipientRefusedError) as exc:
        GmailBackend("a@gmail.com", "x", "Site", connect=Smtp).send(EmailMessage(WHO, "k", "g"))
    assert WHO not in str(exc.value)


# ---------- İşçi süreci ve haftalık hatırlatma ----------


def test_worker_waits_30_minutes_after_mail_failure(factory, engine):
    calls, now = [], {"v": T}
    runner = DueRunner(factory, engine, get_settings(), clock=lambda: now["v"], network=lambda: True,
                       checks=lambda *a, **k: None, fx=lambda *a: None, news=lambda *a: 1,
                       mail=lambda f, when, net: calls.append(when) or False, report=lambda *a: None)
    for _ in range(40):
        now["v"] += timedelta(minutes=1)
        runner.run_due()
    assert len(calls) == 2 and calls[1] - calls[0] == timedelta(minutes=30)


def test_weekly_reminder_lists_only_prices_not_read_automatically(db, outbox, factory, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_notify_email", "admin@example.com")
    hb = make_service(db, "Hepsiburada", check_mode=CheckMode.MANUAL)
    add_price(db, make_plan(db, hb, "Premium"), "69.90", date(2026, 1, 1))
    make_plan(db, hb, "Eski", is_active=False)
    google = make_service(db, "Google AI", slug="google-ai")
    make_plan(db, google, "Google AI Pro Öğrenci", manual_check=True)  # teklifine her gün bakılıyor: hatırlatılmaz
    duo = make_service(db, "Duolingo", slug="duolingo")
    make_plan(db, duo, "Super Aile", Period.YEARLY, Channel.APP_STORE)
    make_plan(db, duo, "Super", Period.YEARLY, source_url="https://example.com/giris-isteyen")
    db.commit()

    early = datetime(2026, 12, 22, 5, 0, tzinfo=UTC)  # 08:00
    assert run_mail_jobs(factory, early, lambda: True) and outbox == []
    assert run_mail_jobs(factory, T, lambda: False) and outbox == []  # internet yok: sonraki dakikada yeniden bakılır
    for when in (T, T + timedelta(days=1), T + timedelta(days=6, hours=23)):
        run_mail_jobs(factory, when, lambda: True)
    [mail] = outbox
    assert "Premium · Aylık: sitede 69,90 ₺" in mail.body and "Super · Yıllık: sitede fiyat yok" in mail.body
    assert "Super Aile" not in mail.body and "Eski" not in mail.body and "Google" not in mail.body
    assert "Bakılacak yer: https://example.com/giris-isteyen\n" in mail.body and "Bakılacak yer: https://example.com/tr\n" in mail.body
    run_mail_jobs(factory, T + timedelta(days=7), lambda: True)
    assert len(outbox) == 2


def test_unsent_reminder_is_not_marked_done(db, monkeypatch):
    make_plan(db, make_service(db, "X", check_mode=CheckMode.MANUAL))
    monkeypatch.setattr(get_settings(), "admin_notify_email", "admin@example.com")
    monkeypatch.setattr(manual_reminder, "try_send_email", lambda *a: False)
    assert not manual_reminder.send_reminder(db, T)
    assert db.get(JobMark, manual_reminder.MARK) is None


# ---------- Sayfalar ----------


def test_pages_and_links(client, db, spotify):
    assert 'value="spotify" selected' in client.get("/alarm?servis=spotify").text
    privacy = client.get("/gizlilik")
    assert privacy.status_code == 200 and "KVKK" in privacy.text and "48 saat" in privacy.text
    assert "mailto:" not in privacy.text and "@" not in privacy.text  # yöneticinin adresi sitede görünmez
    home = client.get("/").text
    assert 'href="/gizlilik"' in home and 'href="/alarm"' in home
    assert client.get("/yonetim/alarmlar", follow_redirects=False).status_code == 303


def test_stats_have_only_counts(db, spotify):
    subscribe(db, spotify)
    subscribe(db, spotify, "b@example.com")
    counts, waiting = alerts.alert_stats(db)
    assert [(s.name, n) for s, n in counts] == [("Spotify", 2)] and waiting == 0
