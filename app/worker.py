"""İşçi süreci: zamanlanmış işler web sunucusundan ayrı çalışır.

Başlatmak için: .venv/bin/python -m app.worker
(Mac'te LaunchAgent ile kendiliğinden başlar: .venv/bin/python -m scripts.launchagents kur worker)

Saatler .env'den okunur (CHECK_TIMES, FX_TIME), saat dilimi Europe/Istanbul.
"""

import logging
import signal
import sys

from apscheduler.schedulers.base import BaseScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.config import Settings, get_settings
from app.db import SessionLocal, engine
from app.scheduler.due import POLL_SECONDS, DueRunner
from app.timeutil import ISTANBUL

logger = logging.getLogger("app.worker")

# Bütün işler DueRunner.run_due'yu çağırır; neyin yapılacağına o karar verir (app/scheduler/due.py).
# Bu yüzden gecikmiş tetikleme zararsızdır (misfire_grace_time=None); birikenler tek çalışmaya iner.
JOB_DEFAULTS = {"coalesce": True, "max_instances": 1, "misfire_grace_time": None}


def configure(scheduler: BaseScheduler, settings: Settings) -> BaseScheduler:
    runner = DueRunner(SessionLocal, engine, settings)
    for hour, minute in settings.check_time_list:
        scheduler.add_job(
            runner.run_due,
            CronTrigger(hour=hour, minute=minute, timezone=ISTANBUL),
            id=f"checks-{hour:02d}{minute:02d}",
            name=f"Resmi sayfa kontrolü {hour:02d}:{minute:02d}",
        )
    hour, minute = settings.fx_time_value
    scheduler.add_job(
        runner.run_due,
        CronTrigger(hour=hour, minute=minute, timezone=ISTANBUL),
        id="fx",
        name=f"TCMB döviz kuru {hour:02d}:{minute:02d}",
    )
    scheduler.add_job(
        runner.run_due, IntervalTrigger(seconds=POLL_SECONDS), id="catch-up", name="Kaçan işlerin telafisi (her dakika)"
    )
    return scheduler


def build_scheduler(settings: Settings | None = None) -> BlockingScheduler:
    return configure(BlockingScheduler(timezone=ISTANBUL, job_defaults=JOB_DEFAULTS), settings or get_settings())


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.ERROR)  # her dakikalık yoklama log'u doldurmasın
    scheduler = build_scheduler()
    print(f"İşçi süreci başladı (veritabanı: {engine.url.database}). Planlanan işler:", flush=True)
    for job in scheduler.get_jobs():
        print(f"  - {job.name}", flush=True)
    # launchctl süreci SIGTERM ile durdurur: zamanlayıcıyı düzgün kapat
    signal.signal(signal.SIGTERM, lambda *_: scheduler.shutdown(wait=False))
    try:
        scheduler.start()  # Ctrl+C veya launchctl durdurana kadar çalışır
    except (KeyboardInterrupt, SystemExit):
        pass
    print("İşçi süreci durdu.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
