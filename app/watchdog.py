"""Site donarsa kendini yeniden başlatır.

Web sunucusunun olay döngüsü yaklaşık iki dakika hiç cevap vermezse süreç hata koduyla kapanır; launchd (Mac) veya
scripts/serve.py (sunucu) onu hemen yeniden açar. Bilgisayar uyurken süre işlemez.
"""

import asyncio
import logging
import os
import threading
from collections.abc import Callable

logger = logging.getLogger("app.watchdog")


def _restart() -> None:
    os._exit(1)  # normal kapanış donmuş döngüyü beklerdi


def watch(loop: asyncio.AbstractEventLoop, every: float = 15, patience: int = 4,
          give_up: Callable[[], None] = _restart) -> threading.Event:
    """Arka planda döngüyü yoklar. Dönen Event set edilince durur."""
    stopped = threading.Event()

    def run() -> None:
        missed = 0
        while not stopped.wait(every):
            alive = threading.Event()
            try:
                loop.call_soon_threadsafe(alive.set)
            except RuntimeError:  # sunucu kapandı
                return
            missed = 0 if alive.wait(every) else missed + 1
            if missed >= patience and not stopped.is_set():
                logger.critical("Site %d saniyedir cevap vermiyor, yeniden başlatılıyor.", int(every * patience * 2))
                give_up()
                return

    threading.Thread(target=run, name="watchdog", daemon=True).start()
    return stopped
