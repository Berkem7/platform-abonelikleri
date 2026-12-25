"""Kanıt kopyaları sıkıştırılmış saklanır; eskileri çeviren betik hiçbir içeriği kaybetmez."""

import gzip
import os
import time

import pytest

from app import evidence
from scripts import compress_evidence

TEXT = "<html>₺159 / ay, İğne\r\nsatır</html>" * 200


def old_file(base, name, data: bytes, age=3600):
    path = base / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (time.time() - age,) * 2)
    return path


def test_saved_copy_is_small_and_reads_back_exactly(tmp_path):
    evidence.save(tmp_path, "2026-12-24/netflix-110000.html", TEXT)
    [path] = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert path.name == "netflix-110000.html.gz" and path.stat().st_size < len(TEXT) / 10
    assert evidence.read_text(tmp_path, "2026-12-24/netflix-110000.html") == TEXT


def test_uncompressed_old_copy_is_still_readable(tmp_path):
    old_file(tmp_path, "arsiv/eski.html", TEXT.encode())
    assert evidence.read_text(tmp_path, "arsiv/eski.html") == TEXT


@pytest.mark.parametrize("path", ["../gizli.html", "/etc/passwd", "yok.html", "a/../../gizli.html"])
def test_paths_outside_the_folder_are_never_opened(tmp_path, path):
    base = tmp_path / "evidence"
    base.mkdir()
    (tmp_path / "gizli.html").write_text("gizli")
    (tmp_path / "gizli.html.gz").write_bytes(gzip.compress(b"gizli"))
    assert evidence.find(base, path) is None
    with pytest.raises(FileNotFoundError):
        evidence.read_text(base, path)


def test_old_copies_are_compressed_without_losing_a_byte(tmp_path, capsys):
    raw = {"2026-12-05/a.html": TEXT.encode(), "arsiv/b.html": b"\xff\xfe bozuk bayt \x00" * 50, "arsiv/c.txt": b""}
    saved_at = {name: old_file(tmp_path, name, data).stat().st_mtime for name, data in raw.items()}
    (tmp_path / ".gitkeep").touch()
    fresh = old_file(tmp_path, "2026-12-24/yeni.html", b"yaziliyor", age=0)

    assert compress_evidence.main(tmp_path) == 0
    for name, data in raw.items():
        path = evidence.find(tmp_path, name)
        assert path.name.endswith(".gz") and evidence.read(path) == data and not (tmp_path / name).exists()
        assert path.stat().st_mtime == pytest.approx(saved_at[name], abs=1)
    assert fresh.read_bytes() == b"yaziliyor" and (tmp_path / ".gitkeep").exists()  # yazılmakta olana dokunulmaz
    assert "3 dosya" in capsys.readouterr().out
    assert compress_evidence.main(tmp_path) == 0  # ikinci çalıştırma zararsız


def test_original_stays_when_the_copy_is_not_identical(tmp_path, capsys):
    path = old_file(tmp_path, "arsiv/a.html", b"asil")
    (tmp_path / "arsiv/a.html.gz").write_bytes(gzip.compress(b"baska"))
    broken = old_file(tmp_path, "arsiv/b.html", b"asil b")
    (tmp_path / "arsiv/b.html.gz").write_bytes(b"gzip degil")
    assert compress_evidence.main(tmp_path) == 1
    assert path.read_bytes() == b"asil" and broken.read_bytes() == b"asil b"
    assert capsys.readouterr().out.count("SORUN") == 2
