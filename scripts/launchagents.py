"""macOS LaunchAgent'larını kurar: oturum açılınca web sunucusu ve işçi süreci kendiliğinden başlar.

Kullanım:
    .venv/bin/python -m scripts.launchagents kur web      # dosyayı yazar ve başlatır
    .venv/bin/python -m scripts.launchagents kur worker   # zamanlanmış işler (11:00/20:00 kontrol, 10:00 kur)
    .venv/bin/python -m scripts.launchagents kaldir web   # durdurur ve dosyayı siler

Günlük yönetim için: bin/site baslat | durdur | yeniden | durum | log  [web | isci]

Plist dosyası bu makinedeki yollarla üretilir ve ~/Library/LaunchAgents/ içine yazılır;
projeye (git'e) girmez. Sunucu sadece 127.0.0.1'de dinler (ağdaki diğer cihazlara açık değil).
"""

import argparse
import os
import plistlib
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from app.config import BASE_DIR
from scripts.serve import MAX_FILES, WEB_OPTIONS

LABEL_PREFIX = "com.platformabonelikleri"
LAUNCH_AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"
LOG_DIR = Path.home() / "Library" / "Logs" / "PlatformAbonelikleri"


@dataclass(frozen=True)
class Agent:
    name: str
    description: str
    arguments: tuple[str, ...]  # proje köküne göre; ilki .venv içindeki program

    @property
    def label(self) -> str:
        return f"{LABEL_PREFIX}.{self.name}"


AGENTS = {
    "web": Agent(
        name="web",
        description="Web sunucusu (http://127.0.0.1:8000)",
        arguments=(
            ".venv/bin/uvicorn", *WEB_OPTIONS, "--host", "127.0.0.1", "--port", "8000",
        ),
    ),
    "worker": Agent(
        name="worker",
        description="İşçi süreci (zamanlanmış kontroller ve TCMB kuru)",
        arguments=(".venv/bin/python", "-m", "app.worker"),
    ),
}


def build_plist(agent: Agent, project_dir: Path = BASE_DIR, log_dir: Path = LOG_DIR) -> dict:
    program = [str(project_dir / agent.arguments[0]), *agent.arguments[1:]]
    return {
        "Label": agent.label,
        "ProgramArguments": program,
        "WorkingDirectory": str(project_dir),
        "RunAtLoad": True,  # oturum açılınca başla
        "KeepAlive": {"SuccessfulExit": False},  # çökerse yeniden başlat; bilerek durdurulunca başlatma
        "ThrottleInterval": 10,  # art arda çökmede en az 10 sn bekle
        "ProcessType": "Background",
        # macOS'un varsayılanı 256: o kadar bağlantı açılınca site cevap veremez olurdu
        "SoftResourceLimits": {"NumberOfFiles": MAX_FILES},
        "StandardOutPath": str(log_dir / f"{agent.name}.log"),
        "StandardErrorPath": str(log_dir / f"{agent.name}.log"),
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1", "LANG": "tr_TR.UTF-8"},
    }


def plist_path(agent: Agent) -> Path:
    return LAUNCH_AGENTS_DIR / f"{agent.label}.plist"


def _launchctl(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], check=check, capture_output=True, text=True)


def _wait_until_gone(target: str, seconds: float = 20) -> None:
    """bootout beklemeden döner; eski süreç kapanmadan yapılan bootstrap hata verir ve site kapalı kalır."""
    deadline = time.monotonic() + seconds
    while _launchctl("print", target, check=False).returncode == 0 and time.monotonic() < deadline:
        time.sleep(0.2)


def install(agent: Agent) -> Path:
    program = BASE_DIR / agent.arguments[0]
    if not program.exists():
        raise SystemExit(f"{program} bulunamadı. Önce sanal ortamı kurun (.venv).")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LAUNCH_AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    path = plist_path(agent)
    domain = f"gui/{os.getuid()}"
    _launchctl("bootout", f"{domain}/{agent.label}", check=False)  # eski sürüm yüklüyse kaldır
    _wait_until_gone(f"{domain}/{agent.label}")
    with path.open("wb") as f:
        plistlib.dump(build_plist(agent), f)
    subprocess.run(["plutil", "-lint", str(path)], check=True, capture_output=True)
    _launchctl("bootstrap", domain, str(path))
    return path


def uninstall(agent: Agent) -> None:
    _launchctl("bootout", f"gui/{os.getuid()}/{agent.label}", check=False)
    plist_path(agent).unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="macOS LaunchAgent kurulumu")
    parser.add_argument("islem", choices=["kur", "kaldir"])
    parser.add_argument("ajan", choices=sorted(AGENTS))
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        print("LaunchAgent sadece macOS'ta kullanılır.", file=sys.stderr)
        return 1
    agent = AGENTS[args.ajan]
    if args.islem == "kur":
        path = install(agent)
        print(f"Kuruldu ve başlatıldı: {agent.description}\n  Dosya: {path}\n  Log: {LOG_DIR / (agent.name + '.log')}")
    else:
        uninstall(agent)
        print(f"Kaldırıldı: {agent.description}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
