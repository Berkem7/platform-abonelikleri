"""Tema renkleri: kontrast (WCAG 4.5:1), koyu temanın korunması."""

import re

import pytest

from app.config import BASE_DIR

CSS = (BASE_DIR / "app" / "static" / "css" / "site.css").read_text(encoding="utf-8")


def _block(selector_pattern: str) -> dict[str, str]:
    match = re.search(selector_pattern + r"\s*\{(.*?)\n\s*\}", CSS, re.S)
    assert match, selector_pattern
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", match.group(1)))


LIGHT = _block(r"(?m)^:root")
DARK = _block(r'(?m)^:root\[data-theme="dark"\]')
DARK_NO_JS = _block(r"(?m)^  :root:not\(\[data-theme\]\)")


def resolve(theme: dict[str, str], value: str) -> str:
    """var(--x) değerlerini çözer: --nav-active-bg: var(--accent) → #1B45BF."""
    while value.startswith("var("):
        value = theme[value[4:-1].strip()]
    return value


def _luminance(hex_color: str) -> float:
    channels = [int(hex_color.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# (yazı, zemin) çiftleri: sitede gerçekten yan yana gelenler
TEXT_PAIRS = [
    ("--text", "--bg"),
    ("--text", "--surface"),
    ("--text", "--surface-2"),
    ("--text", "--row-head"),
    ("--text", "--header"),
    ("--text-2", "--bg"),
    ("--text-2", "--surface"),
    ("--text-2", "--surface-2"),
    ("--text-2", "--row-head"),
    ("--text-2", "--header"),
    ("--accent", "--bg"),
    ("--accent", "--surface"),
    ("--accent", "--surface-2"),
    ("--accent-text", "--accent"),
    # Kategori sayfası: servis kutusu ve paket kartı (fiyat yazısı --text → --price-to geçişli)
    ("--text", "--card-bg"),
    ("--text-2", "--card-bg"),
    ("--text", "--tile-bg"),
    ("--text-2", "--tile-bg"),
    ("--accent", "--tile-bg"),
    ("--price-to", "--tile-bg"),
    ("--text", "--chan-bg"),
    ("--accent-text", "--grad-from"),
    ("--accent-text", "--grad-to"),
    ("--up-text", "--up-bg"),
    # Kategoriler kutusu
    ("--text", "--side-bg"),
    ("--text-2", "--side-bg"),
    ("--text", "--side-hover"),
    ("--text", "--card-bg"),
    ("--text-2", "--card-bg"),
    ("--text-2", "--side-hover"),
    ("--text", "--side-item-bg"),
    ("--text-2", "--side-item-bg"),
    ("--text", "--chip-bg"),
    ("--text", "--toggle-bg"),
    ("--text", "--toggle-hover"),
    ("--text-2", "--count-bg"),
    # Üst menü, sekmeler, etiketler
    ("--text-2", "--nav-bg"),
    ("--text", "--nav-hover"),
    ("--nav-active-text", "--nav-active-bg"),
    ("--accent-text", "--grad-from"),
    ("--accent-text", "--grad-to"),
    ("--accent", "--nav-bg"),
    ("--accent", "--nav-hover"),
    ("--text", "--promo-to"),
    ("--text-2", "--promo-to"),
    ("--nav-active-hover-text", "--nav-active-hover"),
    ("--text-2", "--tabs-bg"),
    ("--text-2", "--tag-bg"),
    ("--text-2", "--status-bg"),
]


@pytest.mark.parametrize("theme", [LIGHT, DARK], ids=["acik", "koyu"])
@pytest.mark.parametrize(("fg", "bg"), TEXT_PAIRS)
def test_text_contrast_at_least_4_5(theme, fg, bg):
    fg_color, bg_color = resolve(theme, theme[fg]), resolve(theme, theme[bg])
    if bg_color == "transparent":
        # Şeffaf zeminde yazı alttaki zeminin üstünde durur (--bg / --surface, yukarıda denetleniyor)
        bg_color = resolve(theme, theme["--bg"])
    ratio = contrast(fg_color, bg_color)
    assert ratio >= 4.5, f"{fg} / {bg}: {ratio:.2f}"


# Karşılama alanındaki mavi geçişin durakları ve üstünde gezen ışıklar
HERO_STOPS = re.findall(r"#[0-9A-Fa-f]{6}", LIGHT["--hero-bg"])


def test_light_theme_values():
    assert (LIGHT["--bg"], LIGHT["--surface"], LIGHT["--border"], LIGHT["--frame"]) == ("#B2C4E6", "#DCE6F7", "#98AED6", "1px")
    assert LIGHT["--card-bg"] == "#C6D8F7"  # servis kartları bebek mavisi
    assert resolve(LIGHT, LIGHT["--nav-active-bg"]) == LIGHT["--accent"]
    # İkincil yazı eski #475467'den daha koyu
    assert contrast(LIGHT["--text-2"], "#FFFFFF") > contrast("#475467", "#FFFFFF")


def test_light_theme_is_not_near_white():
    """Kullanıcı açık temayı üç kez "çok beyaz" buldu: geniş yüzeyler beyaza yakın olamaz, kart zeminden ayrılır."""
    for name in ("--bg", "--header", "--surface", "--card-bg", "--tile-bg", "--side-bg", "--side-item-bg", "--chip-bg"):
        assert contrast(LIGHT[name], "#FFFFFF") >= 1.2, name
    assert contrast(LIGHT["--bg"], LIGHT["--tile-bg"]) >= 1.3


def test_dark_boxes_stand_out_from_the_page():
    """Koyu temada kutular site zeminiyle aynı tonda olmasın; içindeki paket kartı da kutudan ayrılsın."""
    for theme in (DARK, DARK_NO_JS):
        assert contrast(theme["--bg"], theme["--card-bg"]) >= 1.2
        assert contrast(theme["--bg"], theme["--surface"]) >= 1.2
        assert contrast(theme["--card-bg"], theme["--tile-bg"]) >= 1.15


def test_light_surfaces_are_tinted_blue():
    """Kullanıcı açık temayı "çok beyaz" ve "kahverengi" bulmuştu: yüzeyler ne saf beyaz ne de sıcak tonlu."""
    for name in ("--bg", "--header", "--surface", "--surface-2", "--row-head", "--card-bg", "--chip-bg", "--side-bg",
                 "--side-item-bg", "--side-hover", "--nav-bg", "--nav-hover", "--toggle-bg", "--toggle-hover", "--tabs-bg", "--tag-bg", "--status-bg", "--tile-bg", "--tile-border"):
        color = LIGHT[name]
        assert color.upper() != "#FFFFFF" and int(color[5:7], 16) > int(color[1:3], 16), name


@pytest.mark.parametrize("light", ["--hero-a", "--hero-b", "--hero-c"])
def test_hero_text_is_readable_under_moving_lights(light):
    red, green, blue, alpha = (float(x) for x in re.findall(r"[\d.]+", LIGHT[light]))
    for stop in HERO_STOPS:
        base = [int(stop[i : i + 2], 16) for i in (1, 3, 5)]
        mixed = "#" + "".join(f"{round(b + (c - b) * alpha):02X}" for b, c in zip(base, (red, green, blue), strict=True))
        assert contrast(LIGHT["--hero-text-2"], mixed) >= 4.5, f"{light} / {stop}"
        assert contrast(LIGHT["--hero-accent-from"], mixed) >= 3, f"{light} / {stop}"  # büyük başlık


def test_dark_theme_values():
    expected = {
        "--bg": "#0B1020", "--surface": "#19243E", "--card-bg": "#18233F", "--tile-bg": "#223054", "--text": "#EEF2FB",
        "--accent": "#5EE6C8", "--accent-text": "#0B1F1A", "--grad-from": "#5EE6C8", "--grad-to": "#4FC3F7",
        "--frame": "1px", "--nav-active-bg": "var(--accent)", "--nav-active-text": "var(--accent-text)",
    }
    for theme in (DARK, DARK_NO_JS):
        assert {k: theme[k] for k in expected} == expected
    assert DARK == DARK_NO_JS


def test_every_light_token_has_dark_value():
    """Açık temaya eklenen her değişkenin koyu temada da karşılığı olmalı (yoksa açık değer sızar)."""
    assert set(LIGHT) - {"--dot"} <= set(DARK) | {"--font-body", "--font-display", "--radius", "--radius-sm", "--tap"}
    assert set(DARK) == set(DARK_NO_JS)


def test_browser_cannot_darken_light_theme():
    """Safari 27.3+ açık sayfaları kendisi karartabiliyor; sadece "only light" bunu engeller ("light" yetmez)."""
    light = re.search(r"(?m)^:root\s*\{(.*?)\n\}", CSS, re.S)[1]
    assert re.search(r"color-scheme: only light;", light)
    for name in ("theme-init.js", "theme.js"):  # ilk açılışta ve butona basınca
        js = (BASE_DIR / "app" / "static" / "js" / name).read_text(encoding="utf-8")
        assert 'meta[name="color-scheme"]' in js and '"only light"' in js, name


def test_cards_never_fade_while_scrolling():
    """Kaydırmaya bağlı efekt Safari'de kartları soluk bırakıyordu, bu yüzden kullanılmaz."""
    assert "animation-timeline" not in CSS
