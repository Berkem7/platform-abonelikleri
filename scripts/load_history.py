"""Toplanan eski fiyatları kontrol eder ve ekler.

    python -m scripts.load_history KLASOR            # sadece rapor
    python -m scripts.load_history KLASOR --uygula   # sorunsuz paketleri ekler
"""

import json
import sys
from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.fetchers import get_fetcher
from app.models import AdminUser, Service
from app.models.base import utcnow
from app.services.history_import import apply, prepare
from app.timeutil import today_istanbul


def main() -> None:
    write, added = "--uygula" in sys.argv, 0
    with SessionLocal() as db:
        admin = db.scalars(select(AdminUser).order_by(AdminUser.id)).first()
        for file in sorted(Path(sys.argv[1]).glob("*.json")):
            service = db.scalars(select(Service).where(Service.slug == file.stem)).one()
            for item in prepare(db, service, get_fetcher(file.stem), json.loads(file.read_text(encoding="utf-8")), today_istanbul()):
                runs = " → ".join(f"{r.amount} ({r.first:%d.%m.%y}–{r.last:%d.%m.%y}, {r.copies})" for r in item.periods)
                now = item.current.amount if item.current else "—"
                print(f"{'ATLANDI' if item.problems else 'TAMAM  '} {item.label}: {runs} | yayında {now}"
                      + (f"  !! {'; '.join(item.problems)}" if item.problems else ""))
                if write and not item.problems:
                    added += apply(db, item, admin.email, utcnow())
        db.commit()
    print(f"Eklenen kayıt: {added}" if write else "Sadece rapor; eklemek için --uygula")


if __name__ == "__main__":
    main()
