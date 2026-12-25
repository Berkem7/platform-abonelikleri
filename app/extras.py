"""Pakete dahil olanlar (plans.public_note): cümle değil, simgeli kısa etiketler.

Yazılışı: "+ YT Lite · + Gemini Notebook · + 5 TB · en fazla 4 yıl". İlki belirgin etiket, kalanı küçük yazıdır.
"""

from dataclasses import dataclass

# Yazıda geçen kelime → simge (_macros.html, EXTRA_ICONS); "youtube" için YouTube'un kendi logosu
_ICONS = (("YT ", "youtube"), ("Notebook", "defter"), (" TB", "bulut"), (" GB", "bulut"), (" yıl", "saat"))
_FULL_NAMES = {
    "+ YT Lite": "YouTube Premium Lite dahil",
    "+ YT Premium": "YouTube Premium dahil",
    "+ YT Premium Aile": "YouTube Premium aile planı dahil",
}


@dataclass(frozen=True)
class Extra:
    text: str
    icon: str | None
    title: str | None  # kısaltmanın açık hâli


def split_extras(note: str | None) -> list[Extra]:
    parts = [part.strip() for part in (note or "").split("·")]
    return [
        Extra(text, next((icon for word, icon in _ICONS if word in text), None), _FULL_NAMES.get(text))
        for text in parts if text
    ]
