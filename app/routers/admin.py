"""/yonetim: admin paneli.

Giriş iki adımlıdır (şifre + TOTP). Tüm POST isteklerinde CSRF anahtarı ve Origin kontrol edilir.
"""

from dataclasses import dataclass

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from starlette.datastructures import FormData

from app import evidence
from app.config import get_settings
from app.db import get_db
from app.evidence import EVIDENCE_DIR
from app.models import AdminSession, AdminUser, Category, Plan, PricePoint, Service, SessionStage
from app.models.enums import Channel, CheckMode, CheckTrigger, Currency, Period, PriceStatus, SourceType
from app.ratelimit import LOGIN_LIMIT, limiter
from app.schemas.admin import (
    REVIEW_SOURCE_TYPES,
    ApproveForm,
    CategoryForm,
    EffectiveDateForm,
    ManualPriceForm,
    PlanForm,
    PriceForm,
    RejectForm,
    ServiceForm,
    form_errors,
)
from app.fetchers.base import PageClient
from app.services import auth, review
from app.services.admin_warnings import admin_warnings
from app.services.alerts import alert_stats
from app.services.reports import open_count
from app.services.checks import CheckSkipped, check_service, source_health
from app.templating import templates
from app.text import turkish_sort_key
from app.timeutil import to_istanbul, today_istanbul
from app.web import cookie_name, delete_cookie, same_origin, set_cookie

router = APIRouter(prefix="/yonetim")

LOGIN_ERROR = "E-posta, şifre veya kod hatalı ya da hesap geçici olarak kilitli."

# Yönlendirmeden sonra gösterilen mesajlar (kullanıcı girdisi yansıtılmaz, sadece kod)
MESSAGES = {
    "onaylandi": "Fiyat onaylandı ve sitede yayında.",
    "reddedildi": "Fiyat reddedildi.",
    "duzeltildi": "Eski kayıt reddedildi, düzeltilmiş fiyat onaylanarak eklendi.",
    "fiyat-eklendi": "Fiyat onaylı olarak eklendi.",
    "kaydedildi": "Kaydedildi.",
    "cikis": "Çıkış yapıldı.",
    "kontrol-tamam": "Kontrol tamamlandı.",
    "gecmis-eklendi": "Geçmiş fiyat eklendi; servis sayfasındaki grafikte görünüyor.",
    "duyuru-eklendi": "Duyuru eklendi; servis sayfasında görünüyor.",
    "duyuru-iptal": "Duyuru iptal edildi.",
    "bildirim-kapandi": "Bildirim kapatıldı.",
    "tarih-girildi": "Geçerlilik tarihi kaydedildi; zam ve 1 yıllık değişim artık hesaplanıyor.",
}

SOURCE_TYPE_LABELS = {
    SourceType.OFFICIAL_PAGE: "Resmi sayfa",
    SourceType.APP_STORE: "App Store / Google Play",
    SourceType.OFFICIAL_ANNOUNCEMENT: "Resmi duyuru",
    SourceType.MANUAL: "Elle (kanıt linkiyle)",
    SourceType.ARCHIVE: "Internet Archive",
}


# ---------- Cookie ve güvenlik yardımcıları ----------


def _cookie_names() -> tuple[str, str]:
    return cookie_name("yonetim"), cookie_name("yonetim-giris")


class LoginRequired(Exception):
    pass


class CsrfFailed(Exception):
    pass


@dataclass
class AdminContext:
    admin: AdminUser
    session: AdminSession


def require_admin(request: Request, db: Session = Depends(get_db)) -> AdminContext:
    session_cookie, _ = _cookie_names()
    session = auth.get_session(db, request.cookies.get(session_cookie), SessionStage.ACTIVE, auth.now())
    if session is None:
        db.commit()  # süresi dolan oturumun silinmesi kalıcı olsun
        raise LoginRequired
    return AdminContext(session.admin, session)


async def posted_form(request: Request) -> FormData:
    """Form burada okunur; uçların kendisi "def"tir: veritabanı yavaşlarsa sadece o istek bekler, site donmaz."""
    return await request.form()


def _checked_form(request: Request, form: FormData, expected_csrf: str | None) -> dict:
    if not same_origin(request) or not auth.csrf_matches(expected_csrf, form.get("csrf_token")):
        raise CsrfFailed
    data: dict = {}
    for key in form.keys():
        values = form.getlist(key)
        data[key] = values if key.endswith("_ids") else values[-1]
    return data


def _render(request: Request, name: str, ctx: AdminContext | None, db: Session, status: int = 200, **context):
    if ctx is not None:
        context.setdefault("admin", ctx.admin)
        context.setdefault("csrf_token", ctx.session.csrf_token)
        context["pending_count"] = db.scalar(
            select(func.count()).select_from(PricePoint).where(PricePoint.status == PriceStatus.PENDING)
        )
        context["report_count"] = open_count(db)
    context.setdefault("message", MESSAGES.get(request.query_params.get("mesaj", "")))
    context.setdefault("errors", {})
    context.setdefault("source_type_labels", SOURCE_TYPE_LABELS)
    context.setdefault("source_type_options", [(t.value, SOURCE_TYPE_LABELS[t]) for t in REVIEW_SOURCE_TYPES])
    return templates.TemplateResponse(request, f"admin/{name}", context, status_code=status)


def _redirect(url: str, message: str | None = None) -> RedirectResponse:
    return RedirectResponse(f"{url}?mesaj={message}" if message else url, status_code=303)


# ---------- Giriş ----------


@router.get("/giris", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    session_cookie, login_cookie = _cookie_names()
    if auth.get_session(db, request.cookies.get(session_cookie), SessionStage.ACTIVE, auth.now()):
        return _redirect("/yonetim")
    csrf = auth.new_csrf_token()
    response = _render(request, "login.html", None, db, csrf_token=csrf)
    set_cookie(response, login_cookie, csrf, max_age=3600)
    return response


@router.post("/giris", response_class=HTMLResponse)
@limiter.limit(LOGIN_LIMIT)
def login_submit(request: Request, form: FormData = Depends(posted_form), db: Session = Depends(get_db)):
    session_cookie, login_cookie = _cookie_names()
    if not same_origin(request) or not auth.csrf_matches(request.cookies.get(login_cookie), form.get("csrf_token")):
        raise CsrfFailed

    email = str(form.get("email", "")).strip().lower()[:254]
    password = str(form.get("password", ""))[:1024]
    now = auth.now()
    admin = db.scalars(select(AdminUser).where(AdminUser.email == email)).one_or_none()

    ok = auth.verify_password(admin.password_hash if admin else None, password)
    if admin is not None:
        auth.lock_row(db, admin)  # aynı anda gelen denemeler tek tek sayılsın, 5 deneme sınırı aşılamasın
    if admin is None or auth.is_locked(admin, now) or not ok:
        if admin is not None and not auth.is_locked(admin, now):
            auth.register_failure(db, admin, now)
            db.commit()
        csrf = auth.new_csrf_token()
        response = _render(request, "login.html", None, db, status=400, csrf_token=csrf, error=LOGIN_ERROR, email=email)
        set_cookie(response, login_cookie, csrf, max_age=3600)
        return response

    pending = auth.create_session(db, admin, SessionStage.PASSWORD_OK, now)
    db.commit()
    response = _redirect("/yonetim/dogrulama")
    set_cookie(response, session_cookie, pending.raw_token, max_age=int(auth.PENDING_TTL.total_seconds()))
    delete_cookie(response, login_cookie)
    return response


def _pending_session(request: Request, db: Session) -> AdminSession | None:
    session_cookie, _ = _cookie_names()
    return auth.get_session(db, request.cookies.get(session_cookie), SessionStage.PASSWORD_OK, auth.now())


@router.get("/dogrulama", response_class=HTMLResponse)
def verify_page(request: Request, db: Session = Depends(get_db)):
    session = _pending_session(request, db)
    if session is None:
        db.commit()
        return _redirect("/yonetim/giris")
    return _render(request, "verify.html", None, db, csrf_token=session.csrf_token)


@router.post("/dogrulama", response_class=HTMLResponse)
@limiter.limit(LOGIN_LIMIT)
def verify_submit(request: Request, posted: FormData = Depends(posted_form), db: Session = Depends(get_db)):
    session_cookie, _ = _cookie_names()
    session = _pending_session(request, db)
    if session is None:
        db.commit()
        return _redirect("/yonetim/giris")
    form = _checked_form(request, posted, session.csrf_token)
    admin, now = session.admin, auth.now()
    auth.lock_row(db, admin)  # aynı kod aynı anda iki kez kullanılamasın

    if auth.is_locked(admin, now) or not auth.verify_totp(admin, str(form.get("code", ""))[:20], now):
        if not auth.is_locked(admin, now):
            auth.register_failure(db, admin, now)  # 5. hatada kilitlenir ve oturum silinir
        db.commit()
        if auth.is_locked(admin, now):
            response = _redirect("/yonetim/giris")
            delete_cookie(response, session_cookie)
            return response
        return _render(request, "verify.html", None, db, status=400, csrf_token=session.csrf_token, error=LOGIN_ERROR)

    auth.register_success(admin, now)
    auth.end_session(db, session)
    active = auth.create_session(db, admin, SessionStage.ACTIVE, now)
    db.commit()
    response = _redirect("/yonetim")
    set_cookie(response, session_cookie, active.raw_token, max_age=int(auth.SESSION_TTL.total_seconds()))
    return response


@router.post("/cikis")
def logout(request: Request, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)):
    _checked_form(request, posted, ctx.session.csrf_token)
    auth.end_session(db, ctx.session)
    db.commit()
    response = _redirect("/yonetim/giris", "cikis")
    delete_cookie(response, _cookie_names()[0])
    return response


# ---------- Onay bekleyenler ----------


@router.get("", response_class=HTMLResponse)
def pending_page(request: Request, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    return _render(request, "pending.html", ctx, db, items=review.pending_items(db, today_istanbul()),
                   warnings=admin_warnings(db, auth.now()))


def _review_page(request, ctx, db, point_id: int, status: int = 200, **extra):
    point = db.get(PricePoint, point_id)
    if point is None:
        return _render(request, "error.html", ctx, db, status=404, error="Kayıt bulunamadı.")
    item = review.PendingItem(point, review.current_approved(db, point.plan_id, today_istanbul()))
    extra.setdefault("today", today_istanbul())
    extra.setdefault("seen_day", to_istanbul(point.observed_at).date())
    return _render(request, "review.html", ctx, db, status=status, item=item, **extra)


@router.get("/onay/{point_id}", response_class=HTMLResponse)
def review_page(request: Request, point_id: int, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    return _review_page(request, ctx, db, point_id)


@router.post("/onay/{point_id}/{action}", response_class=HTMLResponse)
def review_submit(
    request: Request, point_id: int, action: str,
    ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db),
):
    data = _checked_form(request, posted, ctx.session.csrf_token)
    now = auth.now()
    form_key = {"onayla": "approve", "reddet": "reject", "duzelt": "correct"}.get(action)
    if form_key is None:
        return _render(request, "error.html", ctx, db, status=404, error="Geçersiz işlem.")
    try:
        point = review.get_pending(db, point_id)
        if action == "onayla":
            review.approve(db, point, ctx.admin.email, ApproveForm.model_validate(data), now)
            message = "onaylandi"
        elif action == "reddet":
            review.reject(db, point, ctx.admin.email, RejectForm.model_validate(data).reason, now)
            message = "reddedildi"
        else:
            review.correct(db, point, ctx.admin.email, PriceForm.model_validate(data), now)
            message = "duzeltildi"
    except ValidationError as exc:
        db.rollback()
        return _review_page(request, ctx, db, point_id, status=400, errors=form_errors(exc), form_key=form_key, data=data)
    except review.ReviewError as exc:
        db.rollback()
        extra = {"unusual": True} if isinstance(exc, review.UnusualChange) else {}
        return _review_page(request, ctx, db, point_id, status=400, error=str(exc), form_key=form_key, data=data, **extra)
    db.commit()
    return _redirect("/yonetim", message)


@router.get("/kanit/{point_id}")
def evidence_file(point_id: int, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    """Kanıt kopyası düz metin olarak gösterilir: kaydedilen dış sayfa tarayıcıda çalıştırılmaz."""
    point = db.get(PricePoint, point_id)
    if point is None or not point.evidence_path:
        return Response("Kanıt kopyası yok.", status_code=404, media_type="text/plain; charset=utf-8")
    path = evidence.find(EVIDENCE_DIR, point.evidence_path)
    if path is None:
        return Response("Kanıt kopyası bulunamadı.", status_code=404, media_type="text/plain; charset=utf-8")
    return Response(
        evidence.read(path),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff"},
    )


# ---------- Kaynak sağlığı ----------

# Testlerde sahte siteyle değiştirilebilsin diye fabrika olarak tutulur
page_client_factory = PageClient


@router.get("/kaynaklar", response_class=HTMLResponse)
def sources_page(request: Request, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    return _render(request, "sources.html", ctx, db, rows=source_health(db))


@router.post("/kaynaklar/{service_id}/kontrol", response_class=HTMLResponse)
def source_check_now(
    request: Request, service_id: int, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)
):
    _checked_form(request, posted, ctx.session.csrf_token)
    service = db.get(Service, service_id)
    if service is None:
        return _render(request, "error.html", ctx, db, status=404, error="Servis bulunamadı.")
    try:
        with page_client_factory() as client:
            check_service(db, service, CheckTrigger.MANUAL, client)
    except CheckSkipped as exc:
        db.rollback()
        return _render(request, "sources.html", ctx, db, status=400, rows=source_health(db), error=str(exc))
    db.commit()
    return _redirect("/yonetim/kaynaklar", "kontrol-tamam")


# ---------- Geçerlilik tarihi bilinmeyen fiyatlar ----------


@router.get("/alarmlar", response_class=HTMLResponse)
def alerts_page(request: Request, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    counts, waiting = alert_stats(db)
    return _render(request, "alerts.html", ctx, db, counts=counts, total=sum(n for _, n in counts), waiting=waiting)


@router.get("/tarihsiz", response_class=HTMLResponse)
def undated_page(request: Request, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    return _render(request, "undated.html", ctx, db, points=review.undated_prices(db))


@router.post("/tarihsiz/{point_id}", response_class=HTMLResponse)
def undated_submit(
    request: Request, point_id: int, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)
):
    data = _checked_form(request, posted, ctx.session.csrf_token)
    point = db.get(PricePoint, point_id)
    try:
        if point is None:
            raise review.ReviewError("Kayıt bulunamadı.")
        review.set_effective_date(db, point, ctx.admin.email, EffectiveDateForm.model_validate(data), auth.now())
    except ValidationError as exc:
        db.rollback()
        return _render(request, "undated.html", ctx, db, status=400, points=review.undated_prices(db),
                       form_id=point_id, errors=form_errors(exc), data=data)
    except review.ReviewError as exc:
        db.rollback()
        return _render(request, "undated.html", ctx, db, status=400, points=review.undated_prices(db), error=str(exc))
    db.commit()
    return _redirect("/yonetim/tarihsiz", "tarih-girildi")


# ---------- Elle fiyat girişi ----------


def _plans_for_select(db: Session) -> list[Plan]:
    plans = db.scalars(select(Plan).options(selectinload(Plan.service))).all()
    return sorted(plans, key=lambda p: (turkish_sort_key(p.service.name), p.sort_order, p.id))


@router.get("/fiyat-gir", response_class=HTMLResponse)
def manual_price_page(
    request: Request, paket: int | None = None,
    ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db),
):
    return _render(request, "price_form.html", ctx, db, plans=_plans_for_select(db),
                   data={"plan_id": str(paket or ""), "effective_from": today_istanbul().isoformat()})


@router.post("/fiyat-gir", response_class=HTMLResponse)
def manual_price_submit(request: Request, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)):
    data = _checked_form(request, posted, ctx.session.csrf_token)
    try:
        form = ManualPriceForm.model_validate(data)
        plan = db.get(Plan, form.plan_id)
        if plan is None:
            raise review.ReviewError("Paket bulunamadı.")
        review.add_manual_price(db, plan, ctx.admin.email, form, auth.now())
    except ValidationError as exc:
        db.rollback()
        return _render(request, "price_form.html", ctx, db, status=400, plans=_plans_for_select(db),
                       data=data, errors=form_errors(exc))
    except review.ReviewError as exc:
        db.rollback()
        extra = {"unusual": True} if isinstance(exc, review.UnusualChange) else {}
        return _render(request, "price_form.html", ctx, db, status=400, plans=_plans_for_select(db),
                       data=data, error=str(exc), **extra)
    db.commit()
    return _redirect("/yonetim/fiyat-gir", "fiyat-eklendi")


# ---------- Kategoriler ----------


def _categories(db: Session) -> list[Category]:
    return list(db.scalars(select(Category).order_by(Category.sort_order, Category.id)))


@router.get("/kategoriler", response_class=HTMLResponse)
def categories_page(request: Request, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    return _render(request, "categories.html", ctx, db, categories=_categories(db))


def _category_form(request, ctx, db, category: Category | None, data: dict, status=200, errors=None, error=None):
    return _render(request, "category_form.html", ctx, db, status=status, category=category, data=data,
                   errors=errors or {}, error=error)


@router.get("/kategoriler/yeni", response_class=HTMLResponse)
def category_new(request: Request, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    return _category_form(request, ctx, db, None, {"sort_order": str(len(_categories(db)))})


@router.get("/kategoriler/{category_id}", response_class=HTMLResponse)
def category_edit(request: Request, category_id: int, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    category = db.get(Category, category_id)
    if category is None:
        return _render(request, "error.html", ctx, db, status=404, error="Kategori bulunamadı.")
    data = {"name": category.name, "slug": category.slug, "color": category.color, "sort_order": str(category.sort_order)}
    return _category_form(request, ctx, db, category, data)


@router.post("/kategoriler/{category_key}", response_class=HTMLResponse)
def category_save(request: Request, category_key: str, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)):
    data = _checked_form(request, posted, ctx.session.csrf_token)
    category = None if category_key == "yeni" else db.get(Category, int(category_key)) if category_key.isdecimal() else None
    if category_key != "yeni" and category is None:
        return _render(request, "error.html", ctx, db, status=404, error="Kategori bulunamadı.")
    try:
        form = CategoryForm.model_validate(data)
    except ValidationError as exc:
        return _category_form(request, ctx, db, category, data, status=400, errors=form_errors(exc))
    clash = db.scalars(select(Category).where(Category.slug == form.slug)).one_or_none()
    if clash is not None and clash is not category:
        return _category_form(request, ctx, db, category, data, status=400, errors={"slug": "Bu adres başka bir kategoride kullanılıyor."})
    if category is None:
        category = Category()
        db.add(category)
    category.name, category.slug, category.color, category.sort_order = form.name, form.slug, form.color.upper(), form.sort_order
    db.commit()
    return _redirect("/yonetim/kategoriler", "kaydedildi")


# ---------- Servisler ----------


@router.get("/servisler", response_class=HTMLResponse)
def services_page(request: Request, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    services = db.scalars(select(Service).options(selectinload(Service.category), selectinload(Service.plans))).all()
    services = sorted(services, key=lambda s: turkish_sort_key(s.name))
    return _render(request, "services.html", ctx, db, services=services)


def _service_form(request, ctx, db, service: Service | None, data: dict, status=200, errors=None):
    return _render(request, "service_form.html", ctx, db, status=status, service=service, data=data,
                   categories=_categories(db), check_modes=list(CheckMode), errors=errors or {})


@router.get("/servisler/yeni", response_class=HTMLResponse)
def service_new(request: Request, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    return _service_form(request, ctx, db, None, {"is_active": "on", "check_mode": "auto", "extra_category_ids": []})


@router.get("/servisler/{service_id}", response_class=HTMLResponse)
def service_edit(request: Request, service_id: int, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    service = db.get(Service, service_id)
    if service is None:
        return _render(request, "error.html", ctx, db, status=404, error="Servis bulunamadı.")
    data = {
        "name": service.name, "slug": service.slug, "initials": service.initials,
        "category_id": str(service.category_id),
        "extra_category_ids": [str(c.id) for c in service.extra_categories],
        "official_url": service.official_url or "", "notes": service.notes or "",
        "is_active": "on" if service.is_active else "", "check_mode": service.check_mode.value,
    }
    return _service_form(request, ctx, db, service, data)


@router.post("/servisler/{service_key}", response_class=HTMLResponse)
def service_save(request: Request, service_key: str, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)):
    data = _checked_form(request, posted, ctx.session.csrf_token)
    data.setdefault("extra_category_ids", [])
    service = None if service_key == "yeni" else db.get(Service, int(service_key)) if service_key.isdecimal() else None
    if service_key != "yeni" and service is None:
        return _render(request, "error.html", ctx, db, status=404, error="Servis bulunamadı.")
    try:
        form = ServiceForm.model_validate(data)
    except ValidationError as exc:
        return _service_form(request, ctx, db, service, data, status=400, errors=form_errors(exc))

    categories = {c.id: c for c in _categories(db)}
    errors = {}
    if form.category_id not in categories:
        errors["category_id"] = "Kategori seçin."
    if any(cid not in categories for cid in form.extra_category_ids):
        errors["extra_category_ids"] = "Geçersiz kategori."
    clash = db.scalars(select(Service).where(Service.slug == form.slug)).one_or_none()
    if clash is not None and clash is not service:
        errors["slug"] = "Bu adres başka bir serviste kullanılıyor."
    if errors:
        return _service_form(request, ctx, db, service, data, status=400, errors=errors)

    if service is None:
        service = Service()
        db.add(service)
    service.name, service.slug, service.initials = form.name, form.slug, form.initials
    service.category = categories[form.category_id]
    service.extra_categories = [categories[c] for c in dict.fromkeys(form.extra_category_ids) if c != form.category_id]
    service.official_url, service.notes = form.official_url, form.notes
    service.is_active, service.check_mode = form.is_active, form.check_mode
    db.commit()
    return _redirect(f"/yonetim/servisler/{service.id}", "kaydedildi")


# ---------- Paketler ----------


def _plan_form(request, ctx, db, service: Service, plan: Plan | None, data: dict, status=200, errors=None, error=None):
    has_prices = plan is not None and db.scalar(
        select(func.count()).select_from(PricePoint).where(PricePoint.plan_id == plan.id)
    ) > 0
    return _render(request, "plan_form.html", ctx, db, status=status, service=service, plan=plan, data=data,
                   has_prices=has_prices, periods=list(Period), channels=list(Channel), currencies=list(Currency),
                   errors=errors or {}, error=error)


@router.get("/servisler/{service_id}/paket-ekle", response_class=HTMLResponse)
def plan_new(request: Request, service_id: int, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    service = db.get(Service, service_id)
    if service is None:
        return _render(request, "error.html", ctx, db, status=404, error="Servis bulunamadı.")
    data = {"period": "monthly", "channel": "web", "currency": "TRY", "is_active": "on", "sort_order": str(len(service.plans))}
    return _plan_form(request, ctx, db, service, None, data)


@router.get("/paketler/{plan_id}", response_class=HTMLResponse)
def plan_edit(request: Request, plan_id: int, ctx: AdminContext = Depends(require_admin), db: Session = Depends(get_db)):
    plan = db.get(Plan, plan_id)
    if plan is None:
        return _render(request, "error.html", ctx, db, status=404, error="Paket bulunamadı.")
    data = {
        "name": plan.name, "period": plan.period.value, "channel": plan.channel.value, "currency": plan.currency.value,
        "source_url": plan.source_url or "", "public_note": plan.public_note or "", "notes": plan.notes or "",
        "sort_order": str(plan.sort_order), "manual_check": "on" if plan.manual_check else "",
        "is_active": "on" if plan.is_active else "",
    }
    return _plan_form(request, ctx, db, plan.service, plan, data)


def _save_plan(request: Request, ctx: AdminContext, posted: FormData, db: Session, service: Service, plan: Plan | None):
    data = _checked_form(request, posted, ctx.session.csrf_token)
    try:
        form = PlanForm.model_validate(data)
    except ValidationError as exc:
        return _plan_form(request, ctx, db, service, plan, data, status=400, errors=form_errors(exc))

    if plan is not None:
        has_prices = db.scalar(select(func.count()).select_from(PricePoint).where(PricePoint.plan_id == plan.id)) > 0
        if has_prices and (form.period != plan.period or form.currency != plan.currency):
            # Geçmiş fiyatlar bu dönem ve para birimiyle kaydedildi; değişirse geçmiş anlamını yitirir
            return _plan_form(request, ctx, db, service, plan, data, status=400,
                              error="Fiyat kaydı olan paketin dönemi ve para birimi değiştirilemez. Yeni paket ekleyin.")
    else:
        plan = Plan(service=service)
        db.add(plan)
    plan.name, plan.period, plan.channel, plan.currency = form.name, form.period, form.channel, form.currency
    plan.source_url, plan.notes, plan.sort_order, plan.is_active = form.source_url, form.notes, form.sort_order, form.is_active
    plan.public_note, plan.manual_check = form.public_note, form.manual_check
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _plan_form(request, ctx, db, service, plan if plan.id else None, data, status=400,
                          error="Bu serviste aynı ad, dönem ve kanalda bir paket zaten var.")
    return _redirect(f"/yonetim/servisler/{service.id}", "kaydedildi")


@router.post("/servisler/{service_id}/paket-ekle", response_class=HTMLResponse)
def plan_create(request: Request, service_id: int, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)):
    service = db.get(Service, service_id)
    if service is None:
        return _render(request, "error.html", ctx, db, status=404, error="Servis bulunamadı.")
    return _save_plan(request, ctx, posted, db, service, None)


@router.post("/paketler/{plan_id}", response_class=HTMLResponse)
def plan_update(request: Request, plan_id: int, ctx: AdminContext = Depends(require_admin), posted: FormData = Depends(posted_form), db: Session = Depends(get_db)):
    plan = db.get(Plan, plan_id)
    if plan is None:
        return _render(request, "error.html", ctx, db, status=404, error="Paket bulunamadı.")
    return _save_plan(request, ctx, posted, db, plan.service, plan)


# ---------- Hata yöneticileri (main.py'de kaydedilir) ----------


def login_required_handler(request: Request, exc: LoginRequired) -> Response:
    response = RedirectResponse("/yonetim/giris", status_code=303)
    delete_cookie(response, _cookie_names()[0])
    return response


def csrf_failed_handler(request: Request, exc: CsrfFailed) -> Response:
    return templates.TemplateResponse(
        request, "admin/error.html",
        {"error": "Güvenlik doğrulaması başarısız. Sayfayı yenileyip tekrar deneyin.", "errors": {}, "message": None},
        status_code=403,
    )
