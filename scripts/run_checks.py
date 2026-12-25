"""Resmi sayfa kontrolünü çalıştırır ve sonucu veritabanına yazar (check_runs + onay bekleyen fiyatlar).

Kullanım:
    .venv/bin/python -m scripts.run_checks spotify
    .venv/bin/python -m scripts.run_checks --hepsi
    .venv/bin/python -m scripts.run_checks spotify --dosya deneme.html   # yerel dosyayla deneme

Okuyucu hiçbir fiyatı onaylamaz; değişen fiyatlar /yonetim'de onay bekler.
Sadece okuyup görmek için (yazmadan): python -m scripts.fetch_prices
"""

import argparse
import sys
from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal, engine
from app.fetchers import FETCHERS
from app.fetchers.base import PageClient
from app.models import Service
from app.models.enums import CheckTrigger
from app.scheduler.jobs import check_one
from app.services.checks import RESULT_LABELS

ICONS = {"unchanged": "✅", "changed": "🔔", "suspicious": "⚠️ ", "failed": "❌"}


def main(argv: list[str] | None = None, client: PageClient | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resmi sayfa kontrolünü çalıştırır ve kaydeder.")
    parser.add_argument("servisler", nargs="*", help=f"servis slug'ları: {', '.join(FETCHERS)}")
    parser.add_argument("--hepsi", action="store_true", help="okuyucusu olan tüm aktif servisler")
    parser.add_argument("--dosya", type=Path, help="internete çıkmadan bu HTML dosyasını kullan (tek servisle)")
    args = parser.parse_args(argv)

    if not args.hepsi and not args.servisler:
        parser.error("en az bir servis veya --hepsi verin")
    if args.dosya and (args.hepsi or len(args.servisler) != 1):
        parser.error("--dosya sadece tek servisle kullanılabilir")
    html = args.dosya.read_text(encoding="utf-8") if args.dosya else None

    own_client = client is None
    client = client or PageClient()
    exit_code = 0
    try:
        with SessionLocal() as db:
            print(f"Veritabanı: {db.get_bind().engine.url.database}")
            slugs = list(FETCHERS) if args.hepsi else args.servisler
            services = {s.slug: s for s in db.scalars(select(Service).where(Service.slug.in_(slugs)))}
        for slug in slugs:
            service = services.get(slug)
            if service is None:
                print(f"\n{slug}: servis bulunamadı.")
                exit_code = 2
                continue
            # Kilit altında, her servis kendi işleminde: biri bozulursa diğerleri kaydedilmiş kalır
            result = check_one(SessionLocal, engine, service.id, slug, CheckTrigger.MANUAL, client, html=html)
            if result.run is None:
                print(f"\n{slug}: atlandı — {result.skipped}")
                continue
            run = result.run
            print(f"\n{ICONS[run.result.value]} {service.name}: {RESULT_LABELS[run.result]}")
            for line in run.message.splitlines():
                print(f"   {line}")
            if run.result.value == "failed":
                exit_code = max(exit_code, 1)
    finally:
        if own_client:
            client.close()
    print("\nOnay bekleyen fiyatlar: /yonetim — Kaynak sağlığı: /yonetim/kaynaklar")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
