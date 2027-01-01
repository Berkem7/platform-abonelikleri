"""Ziyaretçi bildirimleri: /bize-ulasin (konu seçmeli form), /bildir (fiyat yanlış / zam geldi) ve /eksik-abonelik (listede olmayan abonelik)."""

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException

from app.db import SessionLocal, engine, get_db
from app.models.base import utcnow
from app.models.enums import ContactTopic
from app.ratelimit import REPORT_LIMIT, limiter
from app.services import reports
from app.services.images import MAX_BYTES, ImageRejected
from app.services.search import active_services
from app.templating import templates
from app.web import form_token, form_token_ok, set_form_token

router = APIRouter()
MAX_BODY = MAX_BYTES + 100_000  # dosya + metin alanları


def follow_up(report_id: int) -> None:
    reports.follow_up(SessionLocal, engine, report_id)


def _page(request: Request, db: Session, *, servis="", message="", errors=None, status=200):
    csrf = form_token(request)
    response = templates.TemplateResponse(
        request, "report_form.html",
        {"services": active_services(db), "selected": servis, "message": message, "errors": errors or {},
         "csrf_token": csrf, "max_message": reports.MAX_MESSAGE},
        status_code=status,
    )
    set_form_token(response, csrf)
    return response


@router.get("/bildir", response_class=HTMLResponse)
def report_page(request: Request, servis: str = "", db: Session = Depends(get_db)):
    return _page(request, db, servis=servis)


@router.post("/bildir", response_class=HTMLResponse)
@limiter.limit(REPORT_LIMIT)
async def report_submit(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    # Boyut, dosya okunmadan önce kontrol edilir
    length = request.headers.get("content-length", "")
    if not length.isdecimal() or int(length) > MAX_BODY:
        return await run_in_threadpool(_page, request, db, errors={"ekran": "Dosya en fazla 5 MB olabilir."}, status=413)
    try:
        form = await request.form(max_files=1, max_fields=10)
    except HTTPException:
        return await run_in_threadpool(_page, request, db, errors={"form": "Form okunamadı. Lütfen tekrar deneyin."}, status=400)
    text = {k: v for k, v in form.items() if isinstance(v, str)}
    upload = form.get("ekran")
    screenshot = await upload.read(MAX_BYTES + 1) if isinstance(upload, UploadFile) and upload.filename else None
    return await run_in_threadpool(_handle_report, request, background, db, text, screenshot)


def _handle_report(request: Request, background: BackgroundTasks, db: Session, text: dict[str, str], screenshot: bytes | None):
    servis, message = text.get("servis", ""), " ".join(text.get("mesaj", "").split())
    if not form_token_ok(request, text.get("csrf_token")):
        return _page(request, db, servis=servis, message=message[:reports.MAX_MESSAGE], status=403,
                     errors={"form": "Sayfa uzun süre açık kalmış. Lütfen tekrar gönderin."})
    service = next((s for s in active_services(db) if s.slug == servis), None)
    errors = {}
    if service is None:
        errors["servis"] = "Listeden bir servis seçin."
    if not reports.MIN_MESSAGE <= len(message) <= reports.MAX_MESSAGE:
        errors["mesaj"] = f"Mesaj {reports.MIN_MESSAGE} ile {reports.MAX_MESSAGE} karakter arasında olmalı."

    if not errors and not text.get("website"):  # doluysa bot: aynı cevap verilir, kayıt açılmaz
        try:
            report = reports.save_report(db, service, message, screenshot, utcnow())
            db.commit()
            background.add_task(follow_up, report.id)
        except ImageRejected as exc:
            errors["ekran"] = str(exc)
        except reports.ReportsFull:
            errors["form"] = "Şu anda yeni bildirim alamıyoruz. Lütfen daha sonra deneyin."
    if errors:
        db.rollback()
        return _page(request, db, servis=servis, message=message[:reports.MAX_MESSAGE], errors=errors, status=400)
    return templates.TemplateResponse(
        request, "alert_message.html",
        {"title": "Teşekkürler, bildiriminizi aldık", "button": None, "link": (f"/{servis}", "Servis sayfasına dön"),
         "text": "Fiyatı resmi sayfadan kontrol edeceğiz. Yanlışsa düzelteceğiz."},
        background=background,
    )


def _clean(value: str) -> str:
    """Tek satır; görünmeyen karakterler atılır (ad, e-postanın konusuna da yazılır)."""
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())


def _missing_page(request: Request, *, name="", message="", errors=None, status=200):
    csrf = form_token(request)
    response = templates.TemplateResponse(
        request, "missing_form.html",
        {"name": name[:reports.MAX_NAME], "message": message[:reports.MAX_MESSAGE], "errors": errors or {},
         "csrf_token": csrf, "max_name": reports.MAX_NAME, "max_message": reports.MAX_MESSAGE},
        status_code=status,
    )
    set_form_token(response, csrf)
    return response


@router.get("/eksik-abonelik", response_class=HTMLResponse)
def missing_page(request: Request, ad: str = ""):
    return _missing_page(request, name=_clean(ad))


@router.post("/eksik-abonelik", response_class=HTMLResponse)
@limiter.limit(REPORT_LIMIT)
async def missing_submit(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    try:
        form = await request.form(max_files=0, max_fields=10)
    except HTTPException:
        return _missing_page(request, errors={"form": "Form okunamadı. Lütfen tekrar deneyin."}, status=400)
    text = {k: v for k, v in form.items() if isinstance(v, str)}
    return await run_in_threadpool(_handle_missing, request, background, db, text)


def _handle_missing(request: Request, background: BackgroundTasks, db: Session, text: dict[str, str]):
    name, message = _clean(text.get("ad", "")), _clean(text.get("mesaj", ""))
    if not form_token_ok(request, text.get("csrf_token")):
        return _missing_page(request, name=name, message=message, status=403,
                             errors={"form": "Sayfa uzun süre açık kalmış. Lütfen tekrar gönderin."})
    errors = {}
    if not reports.MIN_NAME <= len(name) <= reports.MAX_NAME or not any(c.isalnum() for c in name):
        errors["ad"] = f"Aboneliğin adını yazın ({reports.MIN_NAME} ile {reports.MAX_NAME} karakter arasında)."
    if len(message) > reports.MAX_MESSAGE:
        errors["mesaj"] = f"Not en fazla {reports.MAX_MESSAGE} karakter olabilir."
    if not errors and not text.get("website"):  # doluysa bot: aynı cevap verilir, kayıt açılmaz
        try:
            report = reports.save_missing(db, name, message, utcnow())
            db.commit()
            background.add_task(follow_up, report.id)
        except reports.ReportsFull:
            errors["form"] = "Şu anda yeni bildirim alamıyoruz. Lütfen daha sonra deneyin."
    if errors:
        db.rollback()
        return _missing_page(request, name=name, message=message, errors=errors, status=400)
    return templates.TemplateResponse(
        request, "alert_message.html",
        {"title": "Teşekkürler, bildiriminizi aldık", "button": None, "link": ("/aboneliklerim", "Aboneliklerim sayfasına dön"),
         "text": "Resmi fiyatını araştıracağız. Bulabilirsek siteye ekleyeceğiz."},
        background=background,
    )


def _contact_page(request: Request, db: Session, *, konu="", servis="", message="", errors=None, status=200):
    csrf = form_token(request)
    response = templates.TemplateResponse(
        request, "contact_form.html",
        {"topics": list(ContactTopic), "topic": konu, "services": active_services(db), "selected": servis,
         "message": message[:reports.MAX_MESSAGE], "errors": errors or {}, "csrf_token": csrf, "max_message": reports.MAX_MESSAGE},
        status_code=status,
    )
    set_form_token(response, csrf)
    return response


@router.get("/bize-ulasin", response_class=HTMLResponse)
def contact_page(request: Request, db: Session = Depends(get_db)):
    return _contact_page(request, db)


@router.post("/bize-ulasin", response_class=HTMLResponse)
@limiter.limit(REPORT_LIMIT)
async def contact_submit(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    try:
        form = await request.form(max_files=0, max_fields=10)
    except HTTPException:
        return await run_in_threadpool(_contact_page, request, db, errors={"form": "Form okunamadı. Lütfen tekrar deneyin."}, status=400)
    text = {k: v for k, v in form.items() if isinstance(v, str)}
    return await run_in_threadpool(_handle_contact, request, background, db, text)


def _handle_contact(request: Request, background: BackgroundTasks, db: Session, text: dict[str, str]):
    konu, servis, message = text.get("konu", ""), text.get("servis", ""), _clean(text.get("mesaj", ""))
    typed = {"konu": konu, "servis": servis, "message": message}
    if not form_token_ok(request, text.get("csrf_token")):
        return _contact_page(request, db, **typed, status=403, errors={"form": "Sayfa uzun süre açık kalmış. Lütfen tekrar gönderin."})
    topic = next((t for t in ContactTopic if t.value == konu), None)
    service = next((s for s in active_services(db) if s.slug == servis), None)
    errors = {}
    if topic is None:
        errors["konu"] = "Listeden bir konu seçin."
    elif service is None and (servis or topic.is_price):
        errors["servis"] = "Hangi servis olduğunu listeden seçin."
    if not reports.MIN_MESSAGE <= len(message) <= reports.MAX_MESSAGE:
        errors["mesaj"] = f"Mesaj {reports.MIN_MESSAGE} ile {reports.MAX_MESSAGE} karakter arasında olmalı."
    if not errors and not text.get("website"):  # doluysa bot: aynı cevap verilir, kayıt açılmaz
        try:
            report = reports.save_contact(db, topic, service, message, utcnow())
            db.commit()
            background.add_task(follow_up, report.id)
        except reports.ReportsFull:
            errors["form"] = "Şu anda yeni mesaj alamıyoruz. Lütfen daha sonra deneyin."
    if errors:
        db.rollback()
        return _contact_page(request, db, **typed, errors=errors, status=400)
    return templates.TemplateResponse(
        request, "alert_message.html",
        {"title": "Teşekkürler, mesajınızı aldık", "button": None, "link": ("/", "Ana sayfaya dön"),
         "text": "Fiyatı resmi sayfadan kontrol edeceğiz." if topic.is_price else "Yazdığınızı okuyup ilgileneceğiz."},
        background=background,
    )
