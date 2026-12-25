"""/alarm: ziyaretçinin fiyat alarmı ve /gizlilik.

E-postadaki linkler sadece sayfa açar; işlem düğmeyle (POST) yapılır. Posta programları linkleri
kendiliğinden açabildiği için link açılınca alarm açılmaz, kapanmaz veya veri silinmez.
"""

import logging
import re
from enum import StrEnum

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.email.sender import EmailError
from app.models import AlertToken, TokenPurpose
from app.models.base import utcnow
from app.ratelimit import ALERT_LIMIT, TOKEN_LIMIT, limiter
from app.services import alerts
from app.services.search import active_services
from app.templating import templates
from app.web import form_token, form_token_ok, same_origin, set_form_token

logger = logging.getLogger("app.alerts")
router = APIRouter()


class TokenAction(StrEnum):
    CONFIRM = "onay"
    UNSUBSCRIBE = "kapat"
    DELETE_ALL = "sil"

    @property
    def purpose(self) -> TokenPurpose:
        return TokenPurpose[self.name]


def now():
    return utcnow()


def _form_page(request: Request, db: Session, *, servis: str = "", email: str = "", errors=None, status: int = 200):
    csrf = form_token(request)
    response = templates.TemplateResponse(
        request, "alert_form.html",
        {"services": active_services(db), "selected": servis, "email": email, "errors": errors or {}, "csrf_token": csrf},
        status_code=status,
    )
    set_form_token(response, csrf)
    return response


def _message(request: Request, title: str, text: str, *, status: int = 200, **extra):
    return templates.TemplateResponse(
        request, "alert_message.html", {"title": title, "text": text, "button": None, **extra}, status_code=status
    )


@router.get("/alarm", response_class=HTMLResponse)
def alert_page(request: Request, servis: str = "", db: Session = Depends(get_db)):
    return _form_page(request, db, servis=servis)


@router.post("/alarm", response_class=HTMLResponse)
@limiter.limit(ALERT_LIMIT)
def alert_submit(
    request: Request,
    servis: str = Form(""), eposta: str = Form(""), onay: str = Form(""),
    website: str = Form(""), csrf_token: str = Form(""),
    db: Session = Depends(get_db),
):
    if not form_token_ok(request, csrf_token):
        return _form_page(request, db, servis=servis, email=eposta[:254], status=403,
                          errors={"form": "Sayfa uzun süre açık kalmış. Lütfen tekrar gönderin."})
    service = next((s for s in active_services(db) if s.slug == servis), None)
    email = alerts.normalize_email(eposta)
    errors = {}
    if service is None:
        errors["servis"] = "Listeden bir servis seçin."
    if email is None:
        errors["eposta"] = "Geçerli bir e-posta adresi yazın."
    if onay != "1":
        errors["onay"] = "Alarm kurmak için onay kutusunu işaretleyin."
    if errors:
        return _form_page(request, db, servis=servis, email=eposta[:254], errors=errors, status=400)

    if not website:  # insanlara görünmeyen alan; doluysa bot: aynı cevap verilir, kayıt açılmaz
        try:
            alerts.request_alert(db, service, email, now())
            db.commit()
        except IntegrityError:  # aynı form aynı anda iki kez gönderildi: ilki kaydedildi
            db.rollback()
        except alerts.TooManyRequests:
            db.rollback()
            return _form_page(request, db, servis=servis, email=email, status=503,
                              errors={"form": "Bugün çok fazla alarm isteği geldi. Lütfen yarın tekrar deneyin."})
        except EmailError as exc:
            db.rollback()
            logger.error("Doğrulama e-postası gönderilemedi: %s", exc)
            return _form_page(request, db, servis=servis, email=email, status=503,
                              errors={"form": "E-posta şu anda gönderilemedi. Biraz sonra tekrar deneyin."})
    return _message(
        request, "E-postanızı kontrol edin",
        "Size bir e-posta gönderdik. İçindeki linki açıp düğmeye basınca alarmınız çalışmaya başlar. "
        "Birkaç dakikada gelmezse spam klasörüne bakın. Kısa süre önce de istediyseniz ilk gelen e-postayı kullanın.",
    )


def _expired(request: Request):
    return _message(
        request, "Bu link artık geçerli değil",
        "Link daha önce kullanılmış, süresi dolmuş veya kayıt silinmiş olabilir. "
        "Alarmınız hâlâ açıksa aynı formu yeniden doldurun; size yeni bir kapatma linki göndeririz.",
        status=404, link=("/alarm", "Alarm sayfası"),
    )


def _token(db: Session, action: str, raw: str) -> tuple[TokenAction, AlertToken | None]:
    try:
        kind = TokenAction(action)
    except ValueError:
        raise HTTPException(status_code=404) from None
    return kind, alerts.find_token(db, kind.purpose, raw[:200], now())


@router.get("/alarm/{action}/{raw}", response_class=HTMLResponse)
def token_page(request: Request, action: str, raw: str, db: Session = Depends(get_db)):
    kind, token = _token(db, action, raw)
    if token is None:
        return _expired(request)
    if kind == TokenAction.DELETE_ALL:
        return _message(request, "Tüm verileriniz silinsin mi?",
                        "Bu e-posta adresine ait bütün alarmlar ve adresin kendisi silinir. Geri alınamaz.",
                        button="Tüm verilerimi sil", danger=True)
    name = token.subscription.service.name
    if kind == TokenAction.CONFIRM:
        return _message(request, f"{name} alarmı açılsın mı?",
                        f"{name} fiyatı değişince bu adrese e-posta göndereceğiz.", button="Alarmı aç")
    return _message(request, f"{name} alarmı kapatılsın mı?",
                    f"{name} fiyatı değişince artık e-posta almazsınız.", button="Alarmı kapat")


@router.post("/alarm/{action}/{raw}", response_class=HTMLResponse)
@limiter.limit(TOKEN_LIMIT)
def token_submit(request: Request, action: str, raw: str, db: Session = Depends(get_db)):
    # CSRF anahtarı gerekmez: adresteki gizli anahtarı sadece e-postayı alan bilir
    kind, token = _token(db, action, raw)
    if token is None or not same_origin(request):
        return _expired(request)
    home = ("/", "Ana sayfa")
    if kind == TokenAction.CONFIRM:
        try:
            service = alerts.confirm(db, token, now())
        except alerts.AlertLimitReached:
            return _message(request, "Alarm sınırına ulaştınız",
                            f"Bir adresle en fazla {alerts.MAX_SERVICES} servis takip edilebilir. "
                            "Önce başka bir alarmı kapatın.", status=409, link=home)
        result = "Alarm açıldı", f"{service.name} fiyatı değişince size e-posta göndereceğiz."
    elif kind == TokenAction.UNSUBSCRIBE:
        result = "Alarm kapatıldı", f"{alerts.unsubscribe(db, token).name} için artık e-posta almayacaksınız."
    else:
        alerts.delete_all(db, token)
        result = "Verileriniz silindi", "E-posta adresiniz ve bütün alarmlarınız silindi."
    db.commit()
    return _message(request, *result, link=home)


@router.get("/gizlilik", response_class=HTMLResponse)
def privacy_page(request: Request):
    return templates.TemplateResponse(
        request, "privacy.html", {"max_services": alerts.MAX_SERVICES,
                                  "backup_keep_days": get_settings().backup_keep_days,
                                  "mail_service": "Resend" if get_settings().email_backend == "resend" else "Google Gmail"}
    )


class HideAlertTokens(logging.Filter):
    """Erişim kaydına linkteki gizli anahtar yazılmaz: /alarm/kapat/***"""

    _PATH = re.compile(r"(/alarm/[^/?\s]+/)[^\s]+")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self._PATH.sub(r"\1***", a) if isinstance(a, str) else a for a in record.args)
        return True
