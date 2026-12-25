"""TCMB günlük döviz kuru: USD/TRY döviz satış (ForexSelling).

Kaynak TCMB'nin resmi günlük kur dosyasıdır. Kur, dosyadaki bülten tarihiyle saklanır
(hafta sonu ve tatillerde dosya son iş gününün bültenini gösterir; aynı tarih tekrar yazılmaz).
Okunamazsa kur tahmin edilmez, kayıt açılmaz.
"""

import logging
import re
import xml.etree.ElementTree as ET  # nosec B405 — DOCTYPE/ENTITY içeren dosya okunmadan reddedilir
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from sqlalchemy.orm import Session

from app.fetchers.base import FetchError, PageClient, ParseError
from app.models import FxRate

logger = logging.getLogger("app.fx")

TCMB_TODAY_URL = "https://www.tcmb.gov.tr/kurlar/today.xml"


@dataclass(frozen=True)
class TcmbRate:
    day: date
    usd_try: Decimal


class FxOutcome(StrEnum):
    SAVED = "saved"
    ALREADY_SAVED = "already_saved"
    FAILED = "failed"


def parse_tcmb(xml_text: str) -> TcmbRate:
    """TCMB today.xml → bülten tarihi ve USD döviz satış kuru. Beklenen alan yoksa ParseError."""
    if re.search(r"<!(?:DOCTYPE|ENTITY)", xml_text, re.I):
        raise ParseError("TCMB dosyası beklenmeyen tanım içeriyor; okunmadı.")
    try:
        root = ET.fromstring(xml_text)  # nosec B314 — bkz. import notu
    except ET.ParseError as exc:
        raise ParseError(f"TCMB dosyası XML değil: {exc}") from exc
    raw_date = root.get("Tarih") or ""
    match = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", raw_date)
    if root.tag != "Tarih_Date" or not match:
        raise ParseError(f"TCMB bülten tarihi okunamadı: {raw_date!r}")
    day = date(int(match[3]), int(match[2]), int(match[1]))

    usd = root.find("Currency[@CurrencyCode='USD']")
    selling = usd.findtext("ForexSelling") if usd is not None else None
    if usd is None or usd.findtext("Unit") != "1" or not selling:
        raise ParseError("TCMB dosyasında USD döviz satış kuru yok.")
    try:
        amount = Decimal(selling.strip())
    except InvalidOperation as exc:
        raise ParseError(f"USD kuru sayı değil: {selling!r}") from exc
    if amount <= 0:
        raise ParseError(f"USD kuru pozitif değil: {amount}")
    return TcmbRate(day, amount.quantize(Decimal("0.0001")))


def update_fx_rate(db: Session, client: PageClient) -> tuple[FxOutcome, str]:
    """Kuru TCMB'den okur ve kaydeder. Commit etmez; çağıran yönetir."""
    try:
        rate = parse_tcmb(client.get(TCMB_TODAY_URL).text)
    except FetchError as exc:  # ParseError, BlockedError ve robots.txt engeli dahil
        logger.warning("TCMB kuru alınamadı: %s", exc)
        return FxOutcome.FAILED, f"TCMB kuru alınamadı: {exc}"

    existing = db.get(FxRate, rate.day)
    if existing is not None:
        if existing.usd_try != rate.usd_try:
            # TCMB yayınlanmış bülteni değiştirmez; farklıysa üzerine yazılmaz, log'a düşer
            logger.warning("TCMB %s kuru kayıtlıdan farklı: %s ≠ %s", rate.day, rate.usd_try, existing.usd_try)
        return FxOutcome.ALREADY_SAVED, f"{rate.day:%d.%m.%Y} kuru zaten kayıtlı: {existing.usd_try}"
    db.add(FxRate(date=rate.day, usd_try=rate.usd_try))
    db.flush()
    return FxOutcome.SAVED, f"{rate.day:%d.%m.%Y} USD/TRY döviz satış: {rate.usd_try}"
