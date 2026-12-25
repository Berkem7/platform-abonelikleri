"""Kanıt kopyaları (evidence/): okunan resmi sayfaların HTML'i, diskte gzip ile sıkıştırılmış durur.

Kayıtlardaki yol (price_points.evidence_path) sıkıştırılmamış addır: "2026-12-24/netflix-110002.html".
Diskteki dosya "….html.gz"dir; sıkıştırılmadan önce kaydedilmiş düz dosya da okunur.
"""

import gzip
import os
from pathlib import Path

from app.config import get_settings

EVIDENCE_DIR = get_settings().data_path / "evidence"
SUFFIX = ".gz"


def write_file(target: Path, data: bytes) -> None:
    """Yarım dosya kalmasın: önce geçici ada yazılır, sonra yerine konur."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, target)


def save(base_dir: Path, relative: str, text: str) -> None:
    write_file(base_dir / (relative + SUFFIX), gzip.compress(text.encode("utf-8"), compresslevel=6))


def find(base_dir: Path, relative: str) -> Path | None:
    """Kopyanın diskteki dosyası; yoksa veya yol klasörün dışına çıkıyorsa None."""
    base = base_dir.resolve()
    for name in (relative + SUFFIX, relative):
        path = (base / name).resolve()
        if path.is_relative_to(base) and path.is_file():
            return path
    return None


def read(path: Path) -> bytes:
    data = path.read_bytes()
    return gzip.decompress(data) if path.suffix == SUFFIX else data


def read_text(base_dir: Path, relative: str) -> str:
    path = find(base_dir, relative)
    if path is None:
        raise FileNotFoundError(relative)
    return read(path).decode("utf-8")
