"""Yayında siteyi çalıştırır: önce veritabanı güncellemeleri, sonra web sunucusu ve işçi süreci.

    python -m scripts.serve        (HOST, PORT ve .env'deki diğer ayarlar ortam değişkeninden okunur)

İkisi ayrı süreçtir: biri çökerse diğeri çalışmaya devam eder, çöken birkaç saniyede yeniden başlatılır.
Aynı makinede durmalarının sebebi kanıt ve yedek klasörünü (DATA_DIR) paylaşmalarıdır. Mac'te bunun yerine
LaunchAgent kullanılır (scripts/launchagents.py).
"""

import logging
import os
import resource
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field

from app.config import BASE_DIR, get_settings

logger = logging.getLogger("app.serve")

# Bağlantı koruması ve ziyaretçi adresi bizim kodumuzda (app/server_guard.py, app/shield.py):
# --no-proxy-headers olmazsa uvicorn yerel adresten gelen sahte X-Forwarded-For başlığına inanır
WEB_OPTIONS = (
    "app.main:app", "--http", "app.server_guard:GuardedHttpProtocol", "--ws", "none",
    "--no-server-header", "--no-proxy-headers", "--timeout-graceful-shutdown", "10",
)
MAX_FILES = 4096
MIGRATION_TRIES = 12  # veritabanı siteyle aynı anda açılıyor olabilir
STEADY = 600  # bu kadar saniye çalışan süreç sağlam sayılır, bekleme süresi sıfırlanır
MAX_WAIT = 60


@dataclass
class Child:
    name: str
    command: list[str]
    process: subprocess.Popen | None = None
    started: float = 0
    failures: int = 0
    not_before: float = field(default=0)

    def tend(self, now: float) -> None:
        """Çalışmıyorsa başlatır. Art arda çökerse aralar uzar: 1, 2, 4 … en çok 60 saniye."""
        if self.process is not None:
            code = self.process.poll()
            if code is None:
                return
            self.failures = 1 if now - self.started > STEADY else self.failures + 1
            wait = min(2 ** (self.failures - 1), MAX_WAIT)
            logger.error("%s kapandı (kod %s), %d saniye sonra yeniden başlatılacak.", self.name, code, wait)
            self.process, self.not_before = None, now + wait
        if now >= self.not_before:
            self.process, self.started = subprocess.Popen(self.command, cwd=BASE_DIR), now
            logger.info("%s başladı.", self.name)


def migrate(sleep=time.sleep) -> bool:
    for left in reversed(range(MIGRATION_TRIES)):
        if subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BASE_DIR).returncode == 0:
            return True
        logger.error("Veritabanı güncellenemedi. Kalan deneme: %d", left)
        if left:
            sleep(5)
    return False


def supervise(children: list[Child], every: float = 1.0) -> None:
    stopping = []
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stopping.append(True))
    while not stopping:
        for child in children:
            child.tend(time.monotonic())
        time.sleep(every)
    running = [c.process for c in children if c.process is not None and c.process.poll() is None]
    for process in running:
        process.terminate()
    deadline = time.monotonic() + 20
    for process in running:
        try:
            process.wait(max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            process.kill()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()  # yayın ayarları eksikse burada durur ve sebebini yazar
    settings.data_path.mkdir(parents=True, exist_ok=True)
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft != resource.RLIM_INFINITY and soft < MAX_FILES:
        resource.setrlimit(resource.RLIMIT_NOFILE, (MAX_FILES if hard == resource.RLIM_INFINITY else min(MAX_FILES, hard), hard))
    if not migrate():
        return 1
    address = ["--host", os.environ.get("HOST", "127.0.0.1"), "--port", os.environ.get("PORT", "8000")]
    supervise([
        Child("Web sunucusu", [sys.executable, "-m", "uvicorn", *WEB_OPTIONS, *address]),
        Child("İşçi süreci", [sys.executable, "-m", "app.worker"]),
    ])
    return 0


if __name__ == "__main__":
    sys.exit(main())
