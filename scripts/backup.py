"""Veritabanı yedeği. İşçi süreci her gün kendiliğinden alır; bu komut elle almak ve geri yüklemek içindir.

Kullanım:
    .venv/bin/python -m scripts.backup al
    .venv/bin/python -m scripts.backup liste
    .venv/bin/python -m scripts.backup geri-yukle yedekler/abonelik-2026-12-22.sql.gz

Geri yüklemeden önce şu anki veritabanı da "-geri-yukleme-oncesi" adıyla yedeklenir.
Yönetim girişi için yedeğin yanında .env dosyası da gerekir (iki adımlı doğrulamanın anahtarı oradadır).
"""

import argparse
import sys
from pathlib import Path

from app.config import get_settings
from app.services.backup import BackupError, create_backup, list_backups, restore_backup
from app.timeutil import now_istanbul


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Veritabanı yedeği")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("al", help="Bugünün yedeğini şimdi al")
    commands.add_parser("liste", help="Yedekleri göster")
    restore = commands.add_parser("geri-yukle", help="Bir yedeği geri yükle")
    restore.add_argument("dosya", type=Path)
    args = parser.parse_args(argv)
    settings = get_settings()
    now = now_istanbul()
    try:
        if args.command == "al":
            path = create_backup(settings, now.date())
            print(f"Yedek alındı: {path} ({path.stat().st_size / 1024:.0f} KB)")
        elif args.command == "liste":
            backups = list_backups(settings, labelled=True)
            for day, path in backups:
                print(f"{day:%d.%m.%Y}  {path.stat().st_size / 1024:6.0f} KB  {path}")
            if not backups:
                print("Henüz yedek yok.")
        else:
            print(f"DİKKAT: '{settings.db_name}' veritabanındaki her şeyin yerine {args.dosya.name} yedeği geçecek.")
            if input("Devam etmek için EVET yazın: ").strip() != "EVET":
                print("Vazgeçildi, hiçbir şey değişmedi.")
                return 1
            safety = create_backup(settings, now.date(), label=f"-{now:%H%M%S}-geri-yukleme-oncesi")
            print(f"Şu anki hâli yedeklendi: {safety}")
            restore_backup(settings, args.dosya, settings.db_name)
            print("Geri yüklendi. Siteyi yeniden başlatın: bin/site yeniden")
    except BackupError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
