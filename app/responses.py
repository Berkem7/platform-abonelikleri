"""Ortak yanıt sınıfları."""

from fastapi.responses import JSONResponse


class UTF8JSONResponse(JSONResponse):
    """Content-Type başlığında charset=utf-8 olan JSON yanıtı.

    Bazı tarayıcılar (ör. Safari) charset belirtilmeyen JSON'daki Türkçe
    karakterleri yanlış gösteriyor.
    """

    media_type = "application/json; charset=utf-8"
