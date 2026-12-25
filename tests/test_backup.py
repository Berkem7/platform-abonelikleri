"""Günlük veritabanı yedeği: gerçek mysqldump ile test veritabanından alınır."""

import gzip
import shutil
import stat
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import text

from app.config import Settings, get_settings
from app.scheduler import due
from app.scheduler.due import DueRunner
from app.services import admin_warnings as warnings_module
from app.services import backup
from app.services.backup import BackupError, backup_due, create_backup, list_backups, restore_backup
from app.timeutil import ISTANBUL
from scripts import backup as command

TODAY = date(2026, 12, 22)


@pytest.fixture
def settings(tmp_path) -> Settings:
    base = get_settings()
    if not shutil.which("mysqldump", path=base.mysql_bin_dir or None):
        pytest.skip("mysqldump kurulu değil")
    return base.model_copy(update={"db_name": base.test_db_name, "backup_dir": str(tmp_path / "yedek"),
                                   "backup_enabled": True, "backup_keep_days": 30})


def test_backup_is_private_complete_and_leaves_no_partial_file(engine, settings):
    path = create_backup(settings, TODAY)
    assert path.name == f"{settings.db_name}-2026-12-22.sql.gz"
    sql = gzip.decompress(path.read_bytes()).decode()
    assert "CREATE TABLE `price_points`" in sql and "alembic_version" in sql and "-- Dump completed" in sql
    assert settings.db_password.get_secret_value() not in sql
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_restore_brings_the_data_back(engine, settings):
    count, version = "SELECT COUNT(*) FROM job_marks", "SELECT version_num FROM alembic_version"
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO job_marks (name, done_at) VALUES ('yedek-denemesi-ğüş', '2026-12-22 10:00:00')"))
        before = conn.execute(text(version)).scalar()
    try:
        path = create_backup(settings, TODAY)
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM job_marks"))
        restore_backup(settings, path, settings.db_name)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT name FROM job_marks")).scalars().all() == ["yedek-denemesi-ğüş"]
            assert conn.execute(text(version)).scalar() == before
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM job_marks"))
            assert conn.execute(text(count)).scalar() == 0


def test_failed_dump_keeps_old_backups(engine, settings):
    old = create_backup(settings, TODAY - timedelta(days=40))
    broken = settings.model_copy(update={"db_name": settings.db_name, "db_port": 1})
    with pytest.raises(BackupError):
        create_backup(broken, TODAY)
    assert [p for _, p in list_backups(settings)] == [old] and len(list(old.parent.iterdir())) == 1
    with pytest.raises(BackupError, match="MYSQL_BIN_DIR"):
        create_backup(settings.model_copy(update={"mysql_bin_dir": str(old.parent)}), TODAY)


def test_only_expired_daily_backups_are_deleted(settings, monkeypatch):
    monkeypatch.setattr(backup, "_dump", lambda settings, target: target.write_bytes(b"x"))
    folder = settings.backup_path
    folder.mkdir()
    names = [f"{settings.db_name}-2026-11-21.sql.gz", f"{settings.db_name}-2026-11-22.sql.gz", "benim-yedegim.sql.gz",
             f"{settings.db_name}-2026-11-20-101500-geri-yukleme-oncesi.sql.gz"]
    for name in names:
        (folder / name).write_bytes(b"eski")
    create_backup(settings, TODAY, label="-deneme")
    assert backup_due(settings, TODAY)  # ek adlı yedek günlük yedeğin yerine geçmez
    create_backup(settings, TODAY)
    assert {p.name for p in folder.iterdir()} == {names[1], names[2], f"{settings.db_name}-2026-12-22.sql.gz",
                                                 f"{settings.db_name}-2026-12-22-deneme.sql.gz"}


def test_damaged_backup_is_not_restored(settings, tmp_path):
    half, junk = tmp_path / "yarim.sql.gz", tmp_path / "bozuk.sql.gz"
    half.write_bytes(gzip.compress(b"DROP TABLE services;"))
    junk.write_bytes(b"gzip degil")
    for path in (half, junk, tmp_path / "yok.sql.gz"):
        with pytest.raises(BackupError):
            restore_backup(settings, path, settings.db_name)


def test_worker_backs_up_once_a_day_and_retries_quietly(settings, monkeypatch):
    monkeypatch.setattr(backup, "_dump", lambda settings, target: target.write_bytes(b"x"))
    mails, results, calls = [], [False, False, True], []
    monkeypatch.setattr(due, "notify_backup_failed", lambda settings: mails.append(1))
    clock = {"now": datetime(2026, 12, 22, 8, 0, tzinfo=ISTANBUL)}

    def attempt(settings, today):
        calls.append(today)
        ok = results.pop(0) if results else True
        if ok:
            create_backup(settings, today)
        return ok

    runner = DueRunner(None, None, settings, clock=lambda: clock["now"], mail=lambda *a: True, backup=attempt)
    monkeypatch.setattr(runner, "_run", lambda now: None)
    for _ in range(120):  # iki saat
        clock["now"] += timedelta(minutes=1)
        runner.run_due()
    assert len(calls) == 3 and mails == [1]  # yarım saatte bir denendi, e-posta bir kez gitti
    assert not backup_due(settings, TODAY) and backup_due(settings, TODAY + timedelta(days=1))
    assert not backup_due(settings.model_copy(update={"backup_enabled": False}), TODAY + timedelta(days=1))


def test_admin_is_warned_when_backups_stop(settings, monkeypatch):
    monkeypatch.setattr(warnings_module, "get_settings", lambda: settings)
    assert "henüz hiç alınmadı" in warnings_module._backup_warning(TODAY)
    monkeypatch.setattr(backup, "_dump", lambda settings, target: target.write_bytes(b"x"))
    create_backup(settings, TODAY)
    assert warnings_module._backup_warning(TODAY + timedelta(days=2)) is None
    assert "22 Ara 2026" in warnings_module._backup_warning(TODAY + timedelta(days=3))


def test_restore_command_asks_first(settings, monkeypatch, capsys):
    monkeypatch.setattr(command, "get_settings", lambda: settings)
    monkeypatch.setattr(command, "restore_backup", lambda *a: pytest.fail("onaysız geri yüklendi"))
    monkeypatch.setattr("builtins.input", lambda prompt: "hayır")
    assert command.main(["geri-yukle", "x.sql.gz"]) == 1 and "Vazgeçildi" in capsys.readouterr().out
    assert command.main(["liste"]) == 0 and "Henüz yedek yok" in capsys.readouterr().out
