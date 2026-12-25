"""Kontrol sürerken bilgisayarın kendiliğinden uykuya geçmesini geciktirir.

Pildeki Mac'e dokunulmazsa birkaç dakikada uyur; kontrol yarıda, özet e-posta da sonraki uyanmaya kalırdı.
Komut .env'den gelir (KEEP_AWAKE_COMMAND); boşsa hiçbir şey yapılmaz. Kapak kapatılırsa bilgisayar yine uyur.
"""

import logging
import shlex
import subprocess

logger = logging.getLogger("app.scheduler")


class KeepAwake:
    def __init__(self, command: str):
        self._args = shlex.split(command)
        self._process: subprocess.Popen | None = None

    def hold(self) -> None:
        if not self._args or (self._process is not None and self._process.poll() is None):
            return
        try:
            self._process = subprocess.Popen(
                self._args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except OSError as exc:  # uyanık tutulamaması kontrolü engellemesin
            logger.warning("KEEP_AWAKE_COMMAND çalıştırılamadı: %s", exc)

    def release(self) -> None:
        if self._process is None:
            return
        self._process.terminate()
        self._process.wait()
        self._process = None
