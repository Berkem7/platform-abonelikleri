"""macOS LaunchAgent dosyası doğru üretiliyor mu (kurulum yapılmaz)."""

import plistlib
from pathlib import Path

from scripts import launchagents
from scripts.launchagents import AGENTS, build_plist


def test_web_agent_plist(tmp_path):
    project = Path("/Kullanıcı/örnek proje")  # boşluklu ve Türkçe karakterli yol
    plist = build_plist(AGENTS["web"], project_dir=project, log_dir=tmp_path)
    assert plist["Label"] == "com.platformabonelikleri.web"
    assert plist["ProgramArguments"] == [
        "/Kullanıcı/örnek proje/.venv/bin/uvicorn", "app.main:app",
        "--http", "app.server_guard:GuardedHttpProtocol", "--ws", "none", "--no-server-header",
        "--no-proxy-headers", "--timeout-graceful-shutdown", "10",  # sahte X-Forwarded-For'a inanılmaz
        "--host", "127.0.0.1", "--port", "8000",
    ]
    assert plist["WorkingDirectory"] == str(project)
    assert plist["RunAtLoad"] is True
    assert plist["SoftResourceLimits"] == {"NumberOfFiles": 4096}  # varsayılan 256 bağlantıda site kilitlenirdi
    assert plist["KeepAlive"] == {"SuccessfulExit": False}
    assert plist["StandardOutPath"] == str(tmp_path / "web.log")
    # Geçerli bir plist olarak yazılıp geri okunabilmeli
    assert plistlib.loads(plistlib.dumps(plist)) == plist


def test_web_listens_only_on_localhost():
    args = AGENTS["web"].arguments
    assert args[args.index("--host") + 1] == "127.0.0.1"
    assert "--reload" not in args  # arka planda kararlı çalışsın; değişiklikte bin/site yeniden


def test_site_script_exists_and_is_executable():
    script = Path(__file__).resolve().parent.parent / "bin" / "site"
    assert script.is_file() and script.stat().st_mode & 0o111
    text = script.read_text()
    for command in ("baslat)", "durdur)", "yeniden)", "durum)", "log)"):
        assert command in text


def test_worker_agent_plist(tmp_path):
    project = Path("/Kullanıcı/örnek proje")
    plist = build_plist(AGENTS["worker"], project_dir=project, log_dir=tmp_path)
    assert plist["Label"] == "com.platformabonelikleri.worker"
    assert plist["ProgramArguments"] == ["/Kullanıcı/örnek proje/.venv/bin/python", "-m", "app.worker"]
    assert plist["StandardOutPath"] == str(tmp_path / "worker.log")


def test_reinstall_waits_until_the_old_process_is_gone(monkeypatch):
    answers = [0, 0, 113]  # iki kez hâlâ kapanıyor, sonra yok
    calls = []

    def fake(*args, check=True):
        calls.append(args)
        return type("Done", (), {"returncode": answers[len(calls) - 1]})()

    monkeypatch.setattr(launchagents, "_launchctl", fake)
    monkeypatch.setattr(launchagents.time, "sleep", lambda _: None)
    launchagents._wait_until_gone("gui/501/ornek")
    assert calls == [("print", "gui/501/ornek")] * 3
