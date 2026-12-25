"""/yonetim altındaki araçlar: geçmiş fiyat, duyurulan zam, kullanıcı bildirimleri."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.db import get_db
from app.fetchers.base import FetchError, PageClient
from app.models import Announcement, Plan, UserReport
from app.routers.admin import AdminContext, _checked_form, _plans_for_select, _redirect, _render, posted_form, require_admin
from app.schemas.admin import AnnouncementForm, ArchivePriceForm, form_errors
from app.services import announcements, auth, history, reports
from app.services.review import ReviewError
from app.timeutil import today_istanbul

router = APIRouter(prefix="/yonetim")
archive_client_factory = PageClient  # testlerde sahte siteyle değiştirilir


# ---------- Geçmiş fiyat ----------


def _history_page(request, ctx, db, plan: Plan | None, status=200, **extra):
    extra.setdefault("data", {})
    extra.setdefault("copies", None)
    urls = history.official_urls(db, plan) if plan else []
    extra.setdefault("address", urls[0] if urls else "")
    return _render(request, "history.html", ctx, db, status=status, plans=_plans_for_select(db), plan=plan, urls=urls, **extra)


@router.get("/gecmis", response_class=HTMLResponse)
def history_page(
    request: Request, paket: str = "", adres: str = "",
    ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db),
):
    """Paket seçilince resmi adresi, adres de seçilince arşiv kopyaları listelenir."""
    plan = db.get(Plan, int(paket)) if paket.isdecimal() and len(paket) < 10 else None
    adres = adres.strip()[:400]
    if plan is None or not adres:
        return _history_page(request, ctx, db, plan)
    try:
        history.ensure_official(db, plan, adres)
        with archive_client_factory() as client:
            copies = history.list_copies(client, adres)
    except (ReviewError, FetchError) as exc:
        return _history_page(request, ctx, db, plan, status=400, address=adres, error=str(exc))
    return _history_page(request, ctx, db, plan, address=adres, copies=copies)


@router.post("/gecmis/{plan_id}", response_class=HTMLResponse)
def history_submit(
    request: Request, plan_id: int, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)
):
    data = _checked_form(request, posted, ctx.session.csrf_token)
    plan = db.get(Plan, plan_id)
    if plan is None:
        return _render(request, "error.html", ctx, db, status=404, error="Paket bulunamadı.")
    try:
        history.add_archive_price(db, plan, ctx.admin.email, ArchivePriceForm.model_validate(data), auth.now())
    except ValidationError as exc:
        db.rollback()
        return _history_page(request, ctx, db, plan, status=400, data=data, errors=form_errors(exc))
    except ReviewError as exc:
        db.rollback()
        return _history_page(request, ctx, db, plan, status=400, data=data, error=str(exc))
    db.commit()
    return _redirect("/yonetim/gecmis", "gecmis-eklendi")


# ---------- Duyurulan zam ----------


def _announcements_page(request, ctx, db, status=200, **extra):
    extra.setdefault("data", {})
    return _render(request, "announcements.html", ctx, db, status=status, plans=_plans_for_select(db),
                   items=announcements.open_announcements(db), today=today_istanbul(), **extra)


@router.get("/duyurular", response_class=HTMLResponse)
def announcements_page(request: Request, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    return _announcements_page(request, ctx, db)


@router.post("/duyurular", response_class=HTMLResponse)
def announcement_submit(request: Request, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)):
    data = _checked_form(request, posted, ctx.session.csrf_token)
    try:
        form = AnnouncementForm.model_validate(data)
        plan = db.get(Plan, form.plan_id)
        if plan is None:
            raise announcements.AnnouncementError("Paket bulunamadı.")
        announcements.announce(db, plan, form, today_istanbul())
    except ValidationError as exc:
        db.rollback()
        return _announcements_page(request, ctx, db, status=400, data=data, errors=form_errors(exc))
    except announcements.AnnouncementError as exc:
        db.rollback()
        return _announcements_page(request, ctx, db, status=400, data=data, error=str(exc))
    db.commit()
    return _redirect("/yonetim/duyurular", "duyuru-eklendi")


@router.post("/duyurular/{item_id}/iptal", response_class=HTMLResponse)
def announcement_cancel(
    request: Request, item_id: int, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)
):
    _checked_form(request, posted, ctx.session.csrf_token)
    item = db.get(Announcement, item_id)
    try:
        if item is None:
            raise announcements.AnnouncementError("Duyuru bulunamadı.")
        announcements.cancel(db, item)
    except announcements.AnnouncementError as exc:
        return _announcements_page(request, ctx, db, status=400, error=str(exc))
    db.commit()
    return _redirect("/yonetim/duyurular", "duyuru-iptal")


# ---------- Kullanıcı bildirimleri ----------


@router.get("/bildirimler", response_class=HTMLResponse)
def reports_page(request: Request, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    waiting, handled = reports.list_reports(db)
    return _render(request, "reports.html", ctx, db, waiting=waiting, handled=handled)


@router.get("/bildirimler/{report_id}/ekran")
def report_screenshot(report_id: int, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    report = db.get(UserReport, report_id)
    path = reports.screenshot_file(report) if report else None
    if path is None:
        return Response("Ekran görüntüsü yok.", status_code=404, media_type="text/plain; charset=utf-8")
    return FileResponse(
        path, media_type="image/png" if path.suffix == ".png" else "image/jpeg",
        headers={"Content-Security-Policy": "default-src 'none'; sandbox"},
    )


@router.post("/bildirimler/{report_id}/kapat", response_class=HTMLResponse)
def report_close(
    request: Request, report_id: int, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)
):
    _checked_form(request, posted, ctx.session.csrf_token)
    report = db.get(UserReport, report_id)
    if report is None:
        return _render(request, "error.html", ctx, db, status=404, error="Bildirim bulunamadı.")
    reports.mark_handled(report, auth.now())
    db.commit()
    return _redirect("/yonetim/bildirimler", "bildirim-kapandi")
