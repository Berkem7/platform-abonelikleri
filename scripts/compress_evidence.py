"""Sıkıştırılmamış kanıt kopyalarını sıkıştırır (tek seferlik; tekrar çalıştırmak zararsızdır).

    .venv/bin/python -m scripts.compress_evidence

Düz dosya, sıkıştırılmış kopyası diskten geri açılıp içeriği birebir aynı çıkmadan kaldırılmaz.
"""

import gzip
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.evidence import EVIDENCE_DIR, SUFFIX, read, write_file

KINDS = {".html", ".txt"}
MIN_AGE = 60  # saniye; şu an yazılıyor olabilecek dosyaya dokunulmaz


def compress(path: Path) -> tuple[int, int]:
    """(eski boyut, yeni boyut). İçerik aynı çıkmazsa düz dosya yerinde kalır ve hata verilir."""
    info = path.stat()
    original = path.read_bytes()
    target = path.with_name(path.name + SUFFIX)
    if not target.exists():
        write_file(target, gzip.compress(original, compresslevel=6))
        os.utime(target, (info.st_atime, info.st_mtime))  # kaydedildiği an korunur
    if read(target) != original:
        raise ValueError("sıkıştırılmış kopya aynı değil, düz dosya bırakıldı")
    path.unlink()
    return len(original), target.stat().st_size


def main(base_dir: Path = EVIDENCE_DIR) -> int:
    limit = time.time() - MIN_AGE
    files = [p for p in sorted(base_dir.rglob("*"))
             if p.suffix in KINDS and p.is_file() and not p.is_symlink() and p.stat().st_mtime < limit]
    before = after = done = 0
    problems = []
    with ThreadPoolExecutor(4) as pool:
        for path, job in [(p, pool.submit(compress, p)) for p in files]:
            try:
                old, new = job.result()
            except (OSError, ValueError, EOFError) as exc:
                problems.append(f"{path.relative_to(base_dir)}: {exc}")
                continue
            before, after, done = before + old, after + new, done + 1
    print(f"{done} dosya sıkıştırıldı: {before / 1e6:.0f} MB → {after / 1e6:.0f} MB")
    for problem in problems:
        print("SORUN", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
