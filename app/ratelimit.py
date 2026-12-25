"""İstek sınırlama (slowapi). Sayaçlar bellekte tutulur; yayında tek süreç için yeterli.

Not: Yayında ters vekil (proxy) arkasında gerçek IP için uvicorn --proxy-headers gerekir (Adım 15).
"""

from slowapi import Limiter

from app.shield import client_key

limiter = Limiter(key_func=lambda request: client_key(request.scope))

LOGIN_LIMIT = "5/minute"
ALERT_LIMIT = "5/minute;20/hour"  # alarm formu e-posta gönderir
REPORT_LIMIT = "3/minute;10/hour"
TOKEN_LIMIT = "30/minute"
