"""Güvenli bağlantı ayarı: ara sertifikasını göndermeyen siteler için eksik halka tamamlanır.

TCMB'nin sunucusu 23 Aralık 2026'dan beri sadece kendi sertifikasını gönderiyor; onu imzalayan ara sertifika
olmadan bağlantı doğrulanamaz. Ara sertifikalar app/certs/ içinde durur (sadece sertifika kurumunun resmi sitesinden).
Doğrulama kapatılmaz ve ara sertifikaya tek başına güvenilmez: zincir yine bilinen bir köke (certifi) ulaşmalıdır.
"""

import ssl
from pathlib import Path

import httpx

from app.config import BASE_DIR

CERTS_DIR = BASE_DIR / "app" / "certs"


def ssl_context(certs_dir: Path = CERTS_DIR) -> ssl.SSLContext:
    context = httpx.create_ssl_context()
    for path in sorted(certs_dir.glob("*.pem")):
        context.load_verify_locations(cafile=path)
    context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN  # Python 3.13+ açık başlatır; ara sertifika kök sayılmasın
    return context
