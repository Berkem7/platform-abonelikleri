"""requirements.txt'teki paketlerin ve onların getirdiklerinin tam sürümlerini requirements.lock'a yazar.

    .venv/bin/python -m scripts.lock_requirements      (requirements.txt değişip pip install yapıldıktan sonra)

Her paketin yanına PyPI'daki dosyalarının SHA-256 özeti yazılır: yayında pip, özeti tutmayan (değiştirilmiş)
paketi kurmaz. Sadece .venv içinde kurulu sürümler kilitlenir; test araçları yayına gitmez.
"""

import re
import sys
from importlib.metadata import PackageNotFoundError, distribution

import httpx
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from app.config import BASE_DIR

TEST_ONLY = {"pytest"}
LINUX = {"sys_platform": "linux", "platform_system": "Linux", "os_name": "posix", "platform_machine": "x86_64"}


def top_level() -> list[Requirement]:
    lines = (BASE_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
    return [Requirement(text) for line in lines if (text := re.sub(r"(^|\s)#.*", "", line).strip())]


def closure() -> dict[str, str]:
    """Ad → kurulu sürüm; sunucuda (Linux) gereken bütün paketler."""
    found: dict[str, str] = {}
    waiting = [r for r in top_level() if canonicalize_name(r.name) not in TEST_ONLY]
    seen: set[tuple[str, frozenset]] = set()
    while waiting:
        need = waiting.pop()
        key = canonicalize_name(need.name), frozenset(need.extras)
        if key in seen:
            continue
        seen.add(key)
        try:
            package = distribution(need.name)
        except PackageNotFoundError as exc:
            raise SystemExit(f"{need.name} kurulu değil: önce .venv/bin/pip install -r requirements.txt") from exc
        found[key[0]] = package.version
        for text in package.requires or []:
            child = Requirement(text)
            if child.marker is None or any(child.marker.evaluate({**LINUX, "extra": e}) for e in need.extras or {""}):
                waiting.append(child)
    return dict(sorted(found.items()))


def main() -> int:
    lines = ["# scripts/lock_requirements.py üretir, elle değiştirilmez."]
    with httpx.Client(timeout=30) as client:
        for name, version in closure().items():
            files = client.get(f"https://pypi.org/pypi/{name}/{version}/json").raise_for_status().json()["urls"]
            wheels = [f for f in files if re.search(r"(cp312-cp312|abi3|py3-none)-(manylinux\w*x86_64|any)", f["filename"].replace(".", "_"))]
            if not wheels:
                print(f"UYARI: {name} {version} için hazır Linux dosyası yok, sunucuda derlenmesi gerekir.")
            hashes = sorted({f["digests"]["sha256"] for f in files})
            lines.append(f"{name}=={version} \\\n" + " \\\n".join(f"    --hash=sha256:{h}" for h in hashes))
    (BASE_DIR / "requirements.lock").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"requirements.lock yazıldı ({len(lines) - 1} paket).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
