"""Servis logoları: app/static/logos/<slug>.png (128×128, köşeleri yuvarlak, arkası saydam).

Logolar markaların App Store sayfalarından ve kendi sitelerinden alındı, burada yerel dosya olarak durur
(ziyaretçinin tarayıcısı başka sunucuya gitmez). Logosu olmayan serviste baş harfler gösterilir.
"""

from pathlib import Path

LOGO_DIR = Path(__file__).parent / "static" / "logos"
# Logo değişince adresi de değişir: tarayıcı sakladığı eski dosyayı kullanmaz
_URLS = {p.stem: f"/static/logos/{p.name}?v={p.stat().st_mtime_ns // 1_000_000:x}" for p in LOGO_DIR.glob("*.png")}


def logo_url(slug: str) -> str | None:
    """Logonun sitedeki adresi; logo yoksa None."""
    return _URLS.get(slug)
