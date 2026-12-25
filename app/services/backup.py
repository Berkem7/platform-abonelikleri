"""Veritabanının günlük yedeği (mysqldump, sıkıştırılmış).

- Günde bir dosya: BACKUP_DIR/abonelik-2026-12-22.sql.gz. BACKUP_KEEP_DAYS günden eski dosyalar silinir;
  alarm e-postaları da yedekte olduğu için bu süre /gizlilik sayfasında yazar.
- Önce geçici dosyaya yazılır; döküm tamamlanmadıysa eski yedeklere dokunulmaz.
- Şifre komut satırında görünmesin diye geçici, sadece sahibinin okuyabildiği bir ayar dosyasıyla verilir.
- Dosyalar sadece sahibine açıktır (0600), git'e girmez.
"""

import gzip
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

from app.config import Settings

TIMEOUT = 300
COMPLETED = b"-- Dump completed"


class BackupError(Exception):
    """Yedek alınamadı veya geri yüklenemedi. Mesajı kullanıcıya gösterilebilir."""


def list_backups(settings: Settings, labelled: bool = False) -> list[tuple[date, Path]]:
    """Günlük yedekler (labelled: ek adla alınanlar da), en yeni önce. Elle konan başka adlı dosyalar sayılmaz ve silinmez."""
    label = "(?:-[a-z0-9-]+)?" if labelled else ""
    pattern = re.compile(rf"{re.escape(settings.db_name)}-(\d{{4}}-\d\d-\d\d){label}\.sql\.gz")
    folder = settings.backup_path
    if not folder.is_dir():
        return []
    found = [(m[1], p) for p in folder.iterdir() if (m := pattern.fullmatch(p.name))]
    return sorted(((date.fromisoformat(day), p) for day, p in found), reverse=True)


@contextmanager
def _client_config(settings: Settings) -> Iterator[str]:
    def quoted(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    fd, name = tempfile.mkstemp(suffix=".cnf")  # mkstemp dosyayı 0600 açar
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"[client]\nhost={quoted(settings.db_host)}\nport={settings.db_port}\nuser={quoted(settings.db_user)}\n"
                    f"password={quoted(settings.db_password.get_secret_value())}\n")
        yield name
    finally:
        os.unlink(name)


def _tool(settings: Settings, name: str) -> str:
    path = shutil.which(name, path=settings.mysql_bin_dir or None)
    if path is None:
        raise BackupError(f"{name} programı bulunamadı. .env'deki MYSQL_BIN_DIR, MySQL'in bin klasörünü göstermeli.")
    return path


def _dump(settings: Settings, target: Path) -> None:
    command = [_tool(settings, "mysqldump")]
    with _client_config(settings) as config, tempfile.TemporaryFile() as errors:
        command += [f"--defaults-extra-file={config}", "--single-transaction", "--no-tablespaces", "--set-gtid-purged=OFF",
                    "--default-character-set=utf8mb4", settings.db_name]
        tail = b""
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors) as process:
            with gzip.open(target, "wb") as out:
                while chunk := process.stdout.read(1 << 16):
                    out.write(chunk)
                    tail = (tail + chunk)[-300:]
            code = process.wait(TIMEOUT)
        if code != 0 or COMPLETED not in tail:
            errors.seek(0)
            detail = errors.read(500).decode("utf-8", "replace").strip()
            raise BackupError(f"mysqldump tamamlanamadı (kod {code}). {detail}".strip())


def create_backup(settings: Settings, today: date, label: str = "") -> Path:
    """Bugünün yedeğini alır (varsa yeniler) ve süresi dolanları siler. label: ayrı adla saklanacak ek yedek."""
    folder = settings.backup_path
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=folder, suffix=".yarim")
        os.close(fd)
        partial = Path(name)
        try:
            _dump(settings, partial)
            final = folder / f"{settings.db_name}-{today.isoformat()}{label}.sql.gz"
            partial.replace(final)
        finally:
            partial.unlink(missing_ok=True)
        for day, path in list_backups(settings, labelled=True):
            if today - day > timedelta(days=settings.backup_keep_days):
                path.unlink()
    except (OSError, subprocess.SubprocessError) as exc:
        raise BackupError(f"Yedek yazılamadı: {exc}") from exc
    return final


def backup_due(settings: Settings, today: date) -> bool:
    backups = list_backups(settings)
    return settings.backup_enabled and (not backups or backups[0][0] < today)


def restore_backup(settings: Settings, source: Path, db_name: str) -> None:
    """Yedeği verilen veritabanına yükler; oradaki aynı adlı tabloların yerine geçer."""
    try:
        with gzip.open(source, "rb") as f:
            sql = f.read()
    except (OSError, EOFError) as exc:
        raise BackupError(f"Yedek dosyası okunamadı veya bozuk: {source.name}") from exc
    if COMPLETED not in sql[-300:]:
        raise BackupError(f"Yedek dosyası yarım: {source.name}")
    with _client_config(settings) as config:
        command = [_tool(settings, "mysql"), f"--defaults-extra-file={config}", "--default-character-set=utf8mb4", db_name]
        try:
            result = subprocess.run(command, input=sql, capture_output=True, timeout=TIMEOUT)
        except (OSError, subprocess.SubprocessError) as exc:
            raise BackupError(f"Geri yükleme çalıştırılamadı: {exc}") from exc
    if result.returncode != 0:
        raise BackupError(f"Geri yükleme tamamlanamadı. {result.stderr[:500].decode('utf-8', 'replace').strip()}")
