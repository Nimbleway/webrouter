"""Build the wheel, make clean venvs outside the checkout, and run commands there with nothing inherited.

Standard library only: ``check.py`` runs on a bare interpreter, never inside the project's own environment.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from tests.standalone.probes._shared import NETGUARD, canonical

ROOT = Path(__file__).resolve().parents[2]
PROBES = Path(__file__).resolve().parent / "probes"
NET_LOG_VAR = "WEB_ROUTER_STANDALONE_NET_LOG"
TIMEOUT_S = 600
_EXTRA = re.compile(r"""extra\s*==\s*["']([^"']+)["']""")


def _uv(*args: str) -> None:
    subprocess.run(["uv", *args], check=True, timeout=TIMEOUT_S, stdout=sys.stderr)


def build_wheel(out: Path) -> Path:
    _uv("build", "--wheel", "--out-dir", str(out), "--project", str(ROOT))
    (wheel,) = out.glob("webrouter-*.whl")
    return wheel


def bin_dir(venv: Path) -> Path:
    return venv / ("Scripts" if sys.platform == "win32" else "bin")


def make_venv(venv: Path, python: str, requirement: str) -> Path:
    """A fresh venv holding only ``requirement``, with the network guard installed; returns its interpreter."""
    _uv("venv", "--quiet", "--python", python, str(venv))
    interpreter = bin_dir(venv) / ("python.exe" if sys.platform == "win32" else "python")
    _uv("pip", "install", "--quiet", "--python", str(interpreter), requirement)
    purelib = subprocess.run(
        [str(interpreter), "-I", "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    shutil.copyfile(PROBES / "netguard.py", Path(purelib) / f"{NETGUARD}.py")
    (Path(purelib) / f"{NETGUARD}.pth").write_text(f"import {NETGUARD}\n", encoding="utf-8")
    return interpreter


def scrubbed_env(venv: Path, home: Path, net_log: Path) -> dict[str, str]:
    """No credentials, proxies or Gateway settings: a PATH to the venv and the system, an empty HOME, the guard."""
    path = [str(bin_dir(venv)), "/usr/bin", "/bin"]
    return {"PATH": os.pathsep.join(path), "HOME": str(home), "LANG": "C.UTF-8", NET_LOG_VAR: str(net_log)}


def run(command: list[str], env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, env=env, cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT_S)


def copy_probes(work: Path) -> Path:
    """The probes, copied out of the checkout so the directory Python prepends holds nothing of the repository."""
    target = work / "probes"
    shutil.copytree(PROBES, target, ignore=shutil.ignore_patterns("__pycache__", "netguard.py"))
    return target


def _requirement(line: str) -> tuple[str, str | None]:
    spec, _, marker = line.partition(";")
    name = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", spec.strip())
    extra = _EXTRA.search(marker)
    return canonical(name.group(0) if name else spec), extra.group(1) if extra else None


def wheel_facts(wheel: Path) -> dict[str, object]:
    """The wheel's top-level packages, entry points and declared dependencies, base and per extra."""
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        info = next(name.split("/")[0] for name in names if name.endswith(".dist-info/METADATA"))
        metadata = archive.read(f"{info}/METADATA").decode()
        entry_points = archive.read(f"{info}/entry_points.txt").decode()
    base: set[str] = set()
    extras: dict[str, set[str]] = {}
    for line in metadata.splitlines():
        if line.startswith("Requires-Dist:"):
            name, extra = _requirement(line.removeprefix("Requires-Dist:"))
            (extras.setdefault(extra, set()) if extra else base).add(name)
    for line in metadata.splitlines():
        if line.startswith("Provides-Extra:"):
            extras.setdefault(line.removeprefix("Provides-Extra:").strip(), set())
    return {
        "packages": sorted({name.split("/")[0] for name in names if not name.split("/")[0].endswith(".dist-info")}),
        "entry_points": sorted(line.split("=")[0].strip() for line in entry_points.splitlines() if "=" in line),
        "requires": sorted(base),
        "extras": {extra: sorted(names) for extra, names in sorted(extras.items())},
    }


def files_under(directory: Path) -> list[str]:
    return sorted(str(path.relative_to(directory)) for path in directory.rglob("*") if path.is_file())
