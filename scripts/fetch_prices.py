"""Fiyat okuyucularını elle çalıştırır ve sonucu yayındaki fiyatlarla karşılaştırır.

Kullanım:
    .venv/bin/python -m scripts.fetch_prices icloud-plus
    .venv/bin/python -m scripts.fetch_prices --hepsi
    .venv/bin/python -m scripts.fetch_prices spotify --dosya tests/fixtures/spotify.html   # internete çıkmaz

Veritabanına YAZMAZ (onay bekleyen kayıt açmak Adım 8'in işi). Sadece okur ve gösterir.
İnternetten okunan her sayfanın kopyası evidence/ klasörüne kaydedilir.
"""

import argparse
import sys
from pathlib import Path

from app.db import SessionLocal
from app.fetchers import FETCHERS, get_fetcher
from app.fetchers.base import FetchReport, PageClient, PlanCheck, Verdict, run_fetcher
from app.services.checks import previous_prices
from app.templating import format_money, format_pct
from app.timeutil import today_istanbul

VERDICT_LABELS = {
    Verdict.UNCHANGED: "aynı",
    Verdict.CHANGED: "DEĞİŞTİ",
    Verdict.NEW: "yeni (yayında yok)",
    Verdict.SUSPICIOUS: "ŞÜPHELİ",
    Verdict.INVALID: "GEÇERSİZ",
    Verdict.MISSING: "BULUNAMADI",
    Verdict.SKIPPED: "okunmadı (bilerek)",
}
ERROR_LABELS = {"blocked": "ENGELLENDİ", "robots": "ROBOTS.TXT İZİN VERMİYOR", "failed": "OKUNAMADI"}


def format_check(check: PlanCheck) -> str:
    spec = check.spec
    found = format_money(check.result.amount, check.result.currency) if check.result else "—"
    previous = format_money(check.previous, spec.currency) if check.previous is not None else "—"
    change = f" ({format_pct(check.change_pct)})" if check.change_pct not in (None, 0) else ""
    line = f"  {spec.name} · {'Aylık' if spec.period == 'monthly' else 'Yıllık'}".ljust(26)
    line += f"okunan: {found:>14}   yayındaki: {previous:>14}   {VERDICT_LABELS[check.verdict]}{change}"
    if check.reason and check.verdict not in (Verdict.UNCHANGED, Verdict.CHANGED, Verdict.NEW):
        line += f" — {check.reason}"
    return line


def print_report(report: FetchReport) -> None:
    print(f"\n{report.fetcher.service_slug}  ({report.fetcher.url})")
    if report.error is not None:
        print(f"  {ERROR_LABELS.get(report.error.kind, 'OKUNAMADI')}: {report.error}")
        print("  Fiyat tahmin edilmez; yayındaki fiyat aynen kalır.")
        return
    for check in report.checks:
        print(format_check(check))
    if report.evidence_path:
        print(f"  Kanıt kopyası: evidence/{report.evidence_path}.gz")


def main(argv: list[str] | None = None, client: PageClient | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fiyat okuyucularını elle çalıştırır (veritabanına yazmaz).")
    parser.add_argument("servisler", nargs="*", help=f"servis slug'ları: {', '.join(FETCHERS)}")
    parser.add_argument("--hepsi", action="store_true", help="okuyucusu olan tüm servisler")
    parser.add_argument("--dosya", type=Path, help="internete çıkmadan bu HTML dosyasını oku (tek servisle)")
    args = parser.parse_args(argv)

    slugs = list(FETCHERS) if args.hepsi else args.servisler
    if not slugs:
        parser.error("en az bir servis veya --hepsi verin")
    unknown = [s for s in slugs if s not in FETCHERS]
    if unknown:
        print(f"Okuyucusu olmayan servis: {', '.join(unknown)}. Mevcut: {', '.join(FETCHERS)}", file=sys.stderr)
        return 2
    if args.dosya and len(slugs) != 1:
        parser.error("--dosya sadece tek servisle kullanılabilir")
    html = args.dosya.read_text(encoding="utf-8") if args.dosya else None

    own_client = client is None
    client = client or PageClient()
    all_ok = True
    try:
        with SessionLocal() as db:
            print(f"Veritabanı: {db.get_bind().engine.url.database} (sadece okunur)")
            for slug in slugs:
                fetcher = get_fetcher(slug)
                report = run_fetcher(fetcher, client, previous_prices(db, fetcher, today_istanbul()), html=html)
                print_report(report)
                all_ok &= report.ok
    finally:
        if own_client:
            client.close()
    print("\nNot: Veritabanına bir şey yazılmadı. Değişen fiyatlar Adım 8'den sonra onaya düşecek.")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
