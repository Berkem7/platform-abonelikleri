"""Eski fiyatları toplar: resmi sayfaların Internet Archive kopyalarını servisin kendi okuyucusuyla okur.

    python -m scripts.collect_history CIKTI_KLASORU [slug ...]

- Veritabanına YAZMAZ; servis başına bir JSON üretir (scripts.load_history kontrol edip ekler).
- Arşive yavaş ve seyrek istek atılır; 429/403 gelirse bir kez uzun beklenir, tekrar olursa durulur.
- Okunamayan kopya atlanır, fiyat tahmin edilmez. Her kopyanın HTML'i evidence/arsiv/ altında saklanır.
- Her ay tek tek okunmaz: seyrek örnek alınır, iki örnek arasında fiyat değişmişse arası ikiye bölünerek daraltılır.
"""

import json
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from app import evidence
from app.evidence import EVIDENCE_DIR
from app.fetchers import FETCHERS, get_fetcher
from app.fetchers.base import CDX_URL, COPY_GAP, BlockedError, Fetcher, FetchError, PageClient, ParseError, RateLimitedError
from scripts.archive_layouts import OLD_URLS, modern_app_store, read_old

FIRST_DAY = "20230101"
SAMPLE_DAYS = 85  # iki örnek arası
MAX_MISSES = 4  # art arda bu kadar kopya okunamazsa daha eskisine bakılmaz (sayfa yapısı farklı)
_COPY = re.compile(r"https?://web\.archive\.org/web/(\d{14})(?:id_)?/(https?://.+)")


class ArchiveStop(Exception):
    """Arşiv bizi yavaşlatmamızı istedi; ısrar edilmez."""


class Archive:
    def __init__(self, client: PageClient):
        self.client = client
        self.last = 0.0
        self.waited = False

    def get(self, url: str):
        time.sleep(max(0.0, self.last + COPY_GAP - time.monotonic()))
        try:
            return self.client.get(url)
        except (BlockedError, RateLimitedError) as exc:
            if "HTTP" not in str(exc):  # arşivlenen sayfanın kendisi bot doğrulaması
                raise ParseError("Kopya bir doğrulama sayfası.") from exc
            if self.waited:
                raise ArchiveStop(str(exc)) from exc
            self.waited = True
            time.sleep(180)
            return self.get(url)
        finally:
            self.last = time.monotonic()

    def copies(self, url: str, start: str, end: str, digits: int) -> list[tuple[str, str]]:
        query = urlencode({"url": url, "output": "json", "fl": "timestamp,original", "filter": "statuscode:200",
                           "collapse": f"timestamp:{digits}", "from": start, "to": end, "limit": 400})
        rows = json.loads(self.get(f"{CDX_URL}?{query}").text or "[]")
        return [(ts, original) for ts, original in rows[1:]]


def day_of(ts: str) -> date:
    return datetime.strptime(ts[:8], "%Y%m%d").date()


def latest_evidence(slug: str, count: int) -> list[str]:
    """Çok sayfalı okuyucuda diğer sayfaların yerine geçecek bugünkü sayfalar (sonuçları kullanılmaz)."""
    pages = []
    for part in range(1, count + 1):
        suffix = f"-{part}" if part > 1 else ""
        files = sorted(EVIDENCE_DIR.glob(f"20*/{slug}-[0-9][0-9][0-9][0-9][0-9][0-9]{suffix}.html*"))
        pages.append(evidence.read(files[-1]).decode("utf-8").split("\n", 1)[1] if files else "")
    return pages


def read(fetcher: Fetcher, index: int, html: str, today: list[str]) -> dict[str, str]:
    """Tek arşiv sayfasından paket → tutar. Başka sayfadan gelen sonuç ve çelişen tutar atılır."""
    url = fetcher.urls[index]
    pages = [(u, html if i == index else today[i]) for i, u in enumerate(fetcher.urls)]
    found: dict[str, set[str]] = {}
    for r in fetcher.parse_pages(pages):
        spec = fetcher.spec(r.plan_key)
        if r.page_url == url and r.currency == spec.currency and r.period == spec.period and r.amount > 0:
            found.setdefault(r.plan_key, set()).add(str(r.amount))
    return {key: amounts.pop() for key, amounts in found.items() if len(amounts) == 1}


def complete(slug: str, html: str, prices: dict[str, str]) -> dict[str, str]:
    try:
        old = read_old(slug, html)
    except ParseError:
        return prices
    if any(old[key] != prices[key] for key in old.keys() & prices.keys()):
        raise ParseError("Aynı paket için iki farklı tutar okundu.")
    return old | prices


def read_any(slug: str, index: int, html: str, today: list[str]) -> dict[str, str]:
    """Önce bugünkü okuyucu; okunamayan paketler sayfanın tanınan eski düzeninden tamamlanır."""
    if urlsplit(get_fetcher(slug).urls[index]).netloc == "apps.apple.com":
        html = modern_app_store(html) or html
    try:
        if prices := read(get_fetcher(slug), index, html, today):
            return complete(slug, html, prices)
        error: Exception = ParseError("Sayfada okunabilen paket yok.")
    except (FetchError, ValueError, TypeError, KeyError, AttributeError, IndexError, StopIteration) as exc:
        error = exc
    try:
        return read_old(slug, html)
    except ParseError:
        # Sonradan incelenebilsin diye okunamayan kopya da saklanır
        evidence.save(EVIDENCE_DIR, f"arsiv-okunamayan/{slug}-{index + 1}-{datetime.now():%H%M%S}.html", html)
        raise error from None


def collect_page(archive: Archive, slug: str, index: int, address: str, today: list[str]) -> tuple[list[dict], str]:
    seen: dict[str, dict] = {}

    def look(ts: str, original: str) -> dict | None:
        if ts not in seen:
            entry = {"ts": ts, "url": f"https://web.archive.org/web/{ts}/{original}", "prices": {}, "error": None}
            try:
                page = archive.get(f"https://web.archive.org/web/{ts}id_/{original}")
                if page.text[:2000].count("\ufffd") > 20:  # sıkıştırılmış ham kopya: arşivin açtığı görünüm istenir
                    page = archive.get(f"https://web.archive.org/web/{ts}/{original}")
                actual = _COPY.fullmatch(page.url)
                if not actual or actual[1][:8] != ts[:8]:
                    raise ParseError("Arşiv başka tarihli bir kopyaya yönlendirdi.")
                entry["prices"] = read_any(slug, index, page.text, today)
                relative = f"arsiv/{slug}-{index + 1}-{ts}.html"
                evidence.save(EVIDENCE_DIR, relative, f"<!-- kaynak: {entry['url']} -->\n{page.text}")
                entry["evidence"] = relative
            except FetchError as exc:
                entry["error"] = str(exc)[:200]
            except (ValueError, TypeError, KeyError, AttributeError, IndexError, StopIteration) as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"[:200]  # eski sayfa yapısı okuyucuya uymuyor
            seen[ts] = entry
        return seen[ts] if seen[ts]["prices"] else None

    copies = archive.copies(address, FIRST_DAY, "20991231", 6)
    if not copies:
        return [], "kopya yok"
    good, misses, last_day = [], 0, None
    for ts, original in reversed(copies):
        if last_day and (last_day - day_of(ts)).days < SAMPLE_DAYS and not misses:
            continue
        if look(ts, original):
            good.append((ts, original))
            misses, last_day = 0, day_of(ts)
        else:
            misses += 1
            if misses >= MAX_MISSES:
                break

    def differs(a: str, b: str) -> bool:
        x, y = seen[a]["prices"], seen[b]["prices"]
        return any(x[k] != y[k] for k in x.keys() & y.keys())

    def narrow(old: str, new: str, between: list[tuple[str, str]], fine: bool) -> None:
        between = [c for c in between if old < c[0] < new and not (c[0] in seen and not seen[c[0]]["prices"])]
        if between:
            middle = between[len(between) // 2]
            if look(*middle) is None:
                return narrow(old, new, between, fine)
            if differs(old, middle[0]):
                narrow(old, middle[0], between, fine)
            if differs(middle[0], new):
                narrow(middle[0], new, between, fine)
        elif not fine and (day_of(new) - day_of(old)).days > 3:
            narrow(old, new, archive.copies(address, old[:8], new[:8], 8), True)

    good.sort()
    for (old, _), (new, _) in zip(good, good[1:]):
        if differs(old, new):
            narrow(old, new, copies, False)
    note = "" if good else "hiçbir kopya okunamadı"
    return sorted(seen.values(), key=lambda e: e["ts"]), note


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    with PageClient() as client:
        archive = Archive(client)
        for slug in sys.argv[2:] or sorted(FETCHERS):
            target = out / f"{slug}.json"
            if target.exists():
                continue
            fetcher = get_fetcher(slug)
            today = latest_evidence(slug, len(fetcher.urls))
            addresses = [(i, u) for i, u in enumerate(fetcher.urls)] + [(0, u) for u in OLD_URLS.get(slug, ())]
            pages = []
            for index, address in addresses:
                try:
                    copies, note = collect_page(archive, slug, index, address, today)
                except ArchiveStop as exc:
                    print(f"DURDU: {exc}", flush=True)
                    return
                except (FetchError, ValueError) as exc:
                    copies, note = [], str(exc)[:200]
                pages.append({"page": index, "address": address, "note": note, "copies": copies})
                read_ok = [c for c in copies if c["prices"]]
                print(f"{slug} [{index + 1}] kopya {len(copies)}, okunan {len(read_ok)} {note}", flush=True)
            target.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"BİTTİ {datetime.now():%H:%M}", flush=True)


if __name__ == "__main__":
    main()
