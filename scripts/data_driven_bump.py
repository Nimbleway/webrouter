"""Move the ``webrouter-data-driven`` pin to its newest release on PyPI, for the scheduled bump workflow.

The data-driven router ships as its own package, pinned exactly in ``pyproject.toml``. This reads the pin and
PyPI's newest release; when PyPI has a newer one it rewrites the pin, adds a changelog fragment and prints the new
version (also to ``$GITHUB_OUTPUT`` as ``version=``). The workflow then refreshes ``uv.lock`` and the requirements
files and opens the pull request. With nothing newer it prints nothing and changes nothing.

    uv run python -m scripts.data_driven_bump            # bump when PyPI has a newer release
    uv run python -m scripts.data_driven_bump --check    # print the pin and PyPI's newest, change nothing
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"
FRAGMENTS = ROOT / "changelog.d"
DIST = "webrouter-data-driven"
PYPI_URL = f"https://pypi.org/pypi/{DIST}/json"
PIN = re.compile(rf'"{DIST}==(?P<version>[^"]+)"')
RELEASE = re.compile(r"\d+(\.\d+)*")
FRAGMENT = "The data-driven router is now `webrouter-data-driven` {version} (was {was})."


def pinned(text: str) -> str:
    """The version ``pyproject.toml``'s text pins; exactly one pin, or ``ValueError``."""
    found = PIN.findall(text)
    if len(found) != 1:
        raise ValueError(f"expected one {DIST}==<version> pin in pyproject.toml, found {len(found)}")
    return str(found[0])


def repinned(text: str, version: str) -> str:
    """``pyproject.toml``'s text with the pin moved to ``version``."""
    return PIN.sub(f'"{DIST}=={version}"', text, count=1)


def newer(latest: str, current: str) -> bool:
    """Whether ``latest`` is a final release above ``current``; a pre-release or odd version never is."""
    if not (RELEASE.fullmatch(latest) and RELEASE.fullmatch(current)):
        return False
    return tuple(map(int, latest.split("."))) > tuple(map(int, current.split(".")))


def latest_on_pypi() -> str:
    """PyPI's newest final release of the package: what its JSON API names as the project's version."""
    with urllib.request.urlopen(PYPI_URL, timeout=30) as response:
        return str(json.load(response)["info"]["version"])


def bump(version: str, root: Path = ROOT) -> str:
    """Pin ``version`` and add its changelog fragment; returns the version it replaced."""
    pyproject = root / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    was = pinned(text)
    pyproject.write_text(repinned(text, version), encoding="utf-8")
    fragment = root / "changelog.d" / f"data-driven-router-{version.replace('.', '-')}.changed.md"
    fragment.write_text(FRAGMENT.format(version=version, was=was) + "\n", encoding="utf-8")
    return was


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="print the pin and PyPI's newest, change nothing")
    args = parser.parse_args(argv)
    current, latest = pinned(PYPROJECT.read_text(encoding="utf-8")), latest_on_pypi()
    if args.check:
        print(f"pinned {current}, newest on PyPI {latest}")
        return 0
    if not newer(latest, current):
        return 0
    bump(latest)
    print(latest)
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as out:
            out.write(f"version={latest}\nwas={current}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
