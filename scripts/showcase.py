"""Sitenin gezilebilen, sunucusuz kopyasını hazırlar (GitHub Pages için).

Kullanım: python -m scripts.showcase CIKTI_KLASORU [--url https://ornek.github.io/proje] [--repo https://github.com/...]

Herkese açık sayfalar uygulamanın kendisinden okunur ve HTML dosyası olarak yazılır. Kopyada veritabanı, yönetim
paneli ve form yoktur; fiyatlar son kontrol günününkidir ve bu gün her sayfanın üstünde yazar.

- Filtreli adresler ayrı klasör olur: /zamlar?donem=6-ay → /zamlar/donem-6-ay/
- Arama ve karşılaştırma tarayıcıda çalışır (showcase_files/vitrin.js); hesap kuralları app/services/compare.py ile aynıdır.
- Kopya arama motorlarına kapalıdır: eski fiyat, güncel fiyat sanılmasın.
"""

import argparse
import json
import os
import re
import shutil
from collections.abc import Callable
from datetime import date
from html import escape, unescape
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from selectolax.lexbor import LexborHTMLParser

from app.timeutil import MONTHS_FULL

FILES = Path(__file__).parent / "showcase_files"
STATIC = Path(__file__).parent.parent / "app" / "static"

START_PAGES = ("/", "/aboneliklerim", "/zamlar", "/karsilastir", "/ara", "/alarm", "/bize-ulasin", "/bildir", "/eksik-abonelik", "/yontem", "/gizlilik")
# Bu ekler ayrı sayfa olur (sıra klasör adını belirler); diğer ekler (?servis=, ?s=, ?q=) sayfayı değiştirmez
PAGE_PARAMS = ("sirala", "kanal", "donem", "kategori", "sayfa")
COMPARE_PARTS = "karsilastir/parcalar.html"
SERVICES_JSON = "api/servisler.json"
SEARCH_GO = 'window.location.href = "/" + encodeURIComponent(service.slug);'
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; form-action 'self'; base-uri 'none'")

_LOCAL_ATTR = re.compile(r'(\s(?:href|src|action|data-api|data-logo)=")([^"]*)(")')
_POST_FORM = re.compile(r'<form\b[^>]*method="post".*?</form>', re.S)
_ROBOTS = re.compile(r'\s*<meta name="robots"[^>]*>')

Fetch = Callable[[str], tuple[int, str]]  # adres → (durum kodu, metin)


def folder(url: str) -> str:
    """Sitedeki adres → kopyadaki klasör: "/zamlar?donem=6-ay&sayfa=2" → "zamlar/donem-6-ay/sayfa-2/"."""
    parts = urlsplit(url)
    params = dict(parse_qsl(parts.query))
    names = [p for p in parts.path.split("/") if p]
    names += [f"{key}-{params[key]}" for key in PAGE_PARAMS if params.get(key)]
    return "".join(f"{name}/" for name in names)


def page_key(url: str) -> str:
    """Aynı kopya sayfasını veren adresler tek kez okunur."""
    parts = urlsplit(url)
    query = "&".join(f"{k}={v}" for k in PAGE_PARAMS for v in [dict(parse_qsl(parts.query)).get(k)] if v)
    return parts.path + (f"?{query}" if query else "")


class Showcase:
    def __init__(self, fetch: Fetch, out: Path, *, site_url: str, public_url: str, repo_url: str, day: date):
        self.fetch, self.out, self.day = fetch, out, day
        self.site_url, self.public_url, self.repo_url = site_url.rstrip("/"), public_url.rstrip("/"), repo_url
        self.base = urlsplit(self.public_url).path  # ör. "/platform-abonelikleri"

    # ---------- adresler ----------

    def link(self, url: str) -> str:
        """Kopyadaki karşılığı; /static ve /renkler.css olduğu yerde kalır, seçim ekleri (?s=) korunur."""
        parts = urlsplit(url)
        if parts.path.startswith("/static/") or parts.path == "/renkler.css":
            return self.base + url
        if parts.path == "/api/servisler":
            return f"{self.base}/{SERVICES_JSON}"
        extra = "&".join(q for q in parts.query.split("&") if q and q.split("=")[0] not in PAGE_PARAMS)
        return f"{self.base}/{folder(url)}" + (f"?{extra}" if extra else "") + (f"#{parts.fragment}" if parts.fragment else "")

    def _is_page(self, url: str) -> bool:
        return url.startswith("/") and not url.startswith(("//", "/static/", "/api/", "/renkler.css"))

    def found_pages(self, html: str) -> set[str]:
        """Sayfadaki iç linkler ve süzme formunun bütün seçenekleri."""
        tree = LexborHTMLParser(html)
        pages = {page_key(a.attributes["href"]) for a in tree.css("a[href]") if self._is_page(a.attributes["href"] or "")}
        for form in tree.css('form[action="/zamlar"]'):
            hidden = [f"{i.attributes['name']}={i.attributes['value']}" for i in form.css('input[type="hidden"]')]
            for option in form.css("select option"):
                value = option.attributes.get("value")
                pages.add(page_key("/zamlar?" + "&".join(hidden + ([f"kategori={value}"] if value else []))))
        return pages

    # ---------- sayfa ----------

    def convert(self, html: str, *, path: str = "/") -> str:
        def rewrite(match: re.Match) -> str:
            url = unescape(match[2])
            if url.startswith(self.site_url + "/"):
                return match[1] + escape(self.public_url + self.link(url[len(self.site_url):])[len(self.base):]) + match[3]
            if url.startswith("/") and not url.startswith("//"):
                return match[1] + escape(self.link(url)) + match[3]
            return match[0]

        html = _POST_FORM.sub('<p class="notice">Bu form gezilebilir kopyada kapalı.</p>', html)
        html = _ROBOTS.sub("", html)
        html = _LOCAL_ATTR.sub(rewrite, html)
        html = _once(html, '<meta charset="utf-8">', f'<meta charset="utf-8">\n  <meta http-equiv="Content-Security-Policy" content="{CSP}">'
                     '\n  <meta name="robots" content="noindex">')
        html = _once(html, "</head>", f'  <link rel="stylesheet" href="{self.base}/vitrin.css">\n'
                     f'  <script src="{self.base}/vitrin.js" defer></script>\n</head>')
        note = (f'<p class="vitrin-note container">Bu, projenin gezilebilir kopyasıdır. Fiyatlar {self.day.day} {MONTHS_FULL[self.day.month - 1]} '
                f'{self.day.year} tarihlidir, formlar kapalıdır. <a href="{escape(self.repo_url)}">Kodlar GitHub\'da</a></p>')
        html = _once(html, "</header>", f"</header>\n  {note}")
        if path == "/gizlilik":
            html = _once(html, "</h1>", '</h1>\n  <p class="notice">Bu kopyada formlar kapalı olduğu için e-posta adresi veya başka bir bilgi '
                         "toplanmaz. Sayfalar GitHub Pages üzerinde durur. Aşağıdaki metin sitenin kendisi içindir.</p>")
        return html

    def write(self, name: str, text: str) -> None:
        target = self.out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    # ---------- karşılaştırma ----------

    def compare_parts(self, values: dict[str, list[tuple[str, str]]]) -> str:
        """Her servisin kartı ve satırları; vitrin.js seçilen servislerinkini yan yana koyar.

        values: servis → her başlık için (karşılaştırılan sayı, karşılaştırma grubu); sayı yoksa boş metin.
        """
        slugs = list(values)
        sections = []
        for slug in slugs:
            other = next(s for s in slugs if s != slug)
            tree = LexborHTMLParser(self._get(f"/karsilastir?s={slug},{other}"))
            card = tree.css_first(".vs-card")
            for extra in card.css(".vs-wins"):
                extra.decompose()
            card.attrs["class"] = "vs-card glow"
            rows = []
            for duel, (value, group) in zip(tree.css(".duel"), values[slug], strict=True):
                row = duel.css_first(".duel-row")
                for extra in row.css(".duel-bar, .best-label"):
                    extra.decompose()
                for note in row.css(".duel-note"):
                    if not note.text(strip=True):
                        note.decompose()
                row.attrs["class"] = "duel-row"
                row.attrs["data-deger"], row.attrs["data-grup"] = value, group
                rows.append(f'<section class="{duel.attributes["class"]}"><h2>{escape(duel.css_first("h2").text())}</h2><ul>{row.html}</ul></section>')
            sections.append(f'<div data-servis="{escape(slug)}"><ul>{card.html}</ul>{"".join(rows)}</div>')
        html = '<!doctype html><html lang="tr"><meta charset="utf-8"><meta name="robots" content="noindex"><title>Karşılaştırma parçaları</title>'
        return _LOCAL_ATTR.sub(lambda m: m[1] + (escape(self.link(unescape(m[2]))) if m[2].startswith("/") else m[2]) + m[3],
                               html + "\n".join(sections) + "</html>\n")

    # ---------- hepsi ----------

    def _get(self, url: str, expected: int = 200) -> str:
        status, text = self.fetch(url)
        if status != expected:
            raise RuntimeError(f"{url}: HTTP {status}")
        return text

    def build(self, compare_values: dict[str, list[tuple[str, str]]]) -> list[str]:
        self.out.mkdir(parents=True, exist_ok=True)
        if any(self.out.iterdir()):
            raise RuntimeError(f"Klasör boş değil: {self.out}")
        shutil.copytree(STATIC, self.out / "static", ignore=shutil.ignore_patterns(".DS_Store"))
        search = self.out / "static" / "js" / "search.js"
        search.write_text(_once(search.read_text(encoding="utf-8"), SEARCH_GO,
                                f'window.location.href = "{self.base}/" + encodeURIComponent(service.slug) + "/";'), encoding="utf-8")
        for name in ("vitrin.js", "vitrin.css"):
            shutil.copy(FILES / name, self.out / name)

        waiting, done = list(START_PAGES), set()
        while waiting:
            url = waiting.pop()
            if url in done:
                continue
            done.add(url)
            html = self._get(url)
            self.write(folder(url) + "index.html", self.convert(html, path=url))
            waiting += sorted(self.found_pages(html) - done)

        self.write("404.html", self.convert(self._get("/boyle-bir-sayfa-yok", expected=404)))
        self.write("renkler.css", self._get("/renkler.css"))
        services = json.loads(self._get("/api/servisler"))
        for service in services["servisler"]:
            service["logo"] = service["logo"] and self.base + service["logo"]
        self.write(SERVICES_JSON, json.dumps(services, ensure_ascii=False))
        if len(compare_values) > 1:
            self.write(COMPARE_PARTS, self.compare_parts(compare_values))
        self.write(".nojekyll", "")
        return sorted(done)


def _once(text: str, old: str, new: str) -> str:
    """Beklenen yer tam bir kez geçmiyorsa sessizce yanlış sayfa üretilmez."""
    if text.count(old) != 1:
        raise RuntimeError(f"Sayfa yapısı değişmiş, {text.count(old)} kez geçiyor: {old[:60]}")
    return text.replace(old, new)


def compare_values(db, today: date) -> dict[str, list[tuple[str, str]]]:
    """Karşılaştırma sayıları ve hangi değerlerin birbiriyle yarışabileceği (aynı para birimi ve dönem)."""
    from app.services.compare import build_rows
    from app.services.pricing import load_summaries

    result = {}
    for summary in sorted(load_summaries(db, today), key=lambda s: s.service.slug):
        cells = []
        for row in build_rows([summary]):
            cell = row.cells[0]
            period = cell.period.value if cell.period and row.key != "annual" else ""
            cells.append(("" if cell.value is None else str(cell.value), f"{cell.currency.value if cell.currency else ''}/{period}"))
        result[summary.service.slug] = cells
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path, help="boş veya olmayan bir klasör")
    parser.add_argument("--url", default="https://berkem7.github.io/platform-abonelikleri")
    parser.add_argument("--repo", default="https://github.com/Berkem7/platform-abonelikleri")
    args = parser.parse_args()

    # Sayfalar aynı süreçte okunur; ziyaretçi sınırı ve sayfa hafızası burada gerekmez
    os.environ["PAGE_RATE_LIMIT"], os.environ["PAGE_CACHE_SECONDS"] = "1000000", "0"
    from fastapi.testclient import TestClient

    from app.config import get_settings
    from app.db import get_db
    from app.main import app
    from app.services.pricing import last_check_time
    from app.timeutil import to_istanbul, today_istanbul

    client = TestClient(app, base_url="http://localhost", follow_redirects=False)

    def fetch(url: str) -> tuple[int, str]:
        response = client.get(url)
        return response.status_code, response.text

    session = get_db()
    try:
        db, today = next(session), today_istanbul()
        checked = last_check_time(db)  # fiyatların günü: resmi sayfalara en son bakılan gün
        showcase = Showcase(fetch, args.out, site_url=get_settings().site_url, public_url=args.url, repo_url=args.repo,
                            day=to_istanbul(checked).date() if checked else today)
        pages = showcase.build(compare_values(db, today))
    finally:
        session.close()
    size = sum(f.stat().st_size for f in args.out.rglob("*") if f.is_file())
    print(f"{len(pages)} sayfa hazır: {args.out} ({size / 1_000_000:.1f} MB)")


if __name__ == "__main__":
    main()
