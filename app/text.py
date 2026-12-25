"""Türkçe metin yardımcıları."""

import unicodedata

_ALPHABET = "abcçdefgğhıijklmnoöprsştuüvwxyz"
# Harfler 200'den başlar: boşluk, rakam ve noktalama (ASCII < 128) harflerden önce gelir
_ORDER = {ch: 200 + i for i, ch in enumerate(_ALPHABET)}


def turkish_lower(text: str) -> str:
    # Python'un lower() fonksiyonu "I" → "i" yapar; Türkçede "I" → "ı", "İ" → "i"
    return text.replace("I", "ı").replace("İ", "i").lower()


def turkish_sort_key(text: str) -> tuple[int, ...]:
    """Türk alfabesine göre sıralama anahtarı (ç, ğ, ı, ö, ş, ü doğru yerde)."""
    return tuple(
        _ORDER.get(ch, ord(ch) if ord(ch) < 128 else 1000 + ord(ch)) for ch in turkish_lower(text)
    )


_FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def search_fold(text: str) -> str:
    """Arama için sadeleştirir: Türkçe küçük harf, aksansız, tek boşluk ("Çay Ö" → "cay o").

    static/js/search.js içindeki fold() ile aynı kuralı uygular.
    """
    folded = turkish_lower(text).translate(_FOLD)
    folded = "".join(ch for ch in unicodedata.normalize("NFKD", folded) if not unicodedata.combining(ch))
    return " ".join(folded.split())
