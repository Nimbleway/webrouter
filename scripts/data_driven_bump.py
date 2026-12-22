"""Move the locked ``webrouter-data-driven`` to its newest release on PyPI, for the scheduled bump workflow.

The data-driven router ships as its own package. ``pyproject.toml`` allows a range of its releases, so a fresh install
takes the newest one; ``uv.lock`` holds the one CI tests. This reads the locked version, the range's upper bound and
PyPI's releases; when PyPI has a final release newer than the lock and inside the range, it adds a changelog
fragment for the newest such release and prints it (also to ``$GITHUB_OUTPUT`` as ``version=``). The workflow then
moves ``uv.lock`` to exactly that version, checks it with ``--verify``, moves the requirements files and opens the pull
request. With nothing newer it prints nothing and changes nothing.

    uv run python -m scripts.data_driven_bump                  # add the fragment when PyPI has a newer release
    uv run python -m scripts.data_driven_bump --check          # print the locked version, the bound and the newest
    uv run python -m scripts.data_driven_bump --verify 0.3.0   # fail unless uv.lock holds 0.3.0
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"
LOCK = ROOT / "uv.lock"
DIST = "webrouter-data-driven"
PYPI_URL = f"https://pypi.org/pypi/{DIST}/json"
RANGE = re.compile(rf'"{DIST}>=(?P<low>[^,"]+),<(?P<high>[^,"]+)"')
RELEASE = re.compile(r"\d+(\.\d+)*")
FRAGMENT = (
    "The locked and tested `webrouter-data-driven` is now {version} (was {was}); the requirements files install it."
)


def ceiling(text: str) -> str:
    """The upper bound of the one ``>=low,<high`` range ``pyproject.toml``'s text allows, or ``ValueError``."""
    found = RANGE.findall(text)
    if len(found) != 1:
        raise ValueError(f"expected one {DIST}>=<low>,<<high> range in pyproject.toml, found {len(found)}")
    return str(found[0][1])


def locked(text: str) -> str:
    """The version ``uv.lock``'s text holds; exactly one, or ``ValueError``."""
    found = [package["version"] for package in tomllib.loads(text).get("package", []) if package["name"] == DIST]
    if len(found) != 1:
        raise ValueError(f"expected one {DIST} package in uv.lock, found {len(found)}")
    return str(found[0])


def release(version: str) -> tuple[int, ...] | None:
    """A final release's numbers; ``None`` for a pre-release or odd version."""
    return tuple(map(int, version.split("."))) if RELEASE.fullmatch(version) else None


def newest(releases: Mapping[str, list[dict[str, Any]]], current: str, below: str) -> str | None:
    """The newest final release above ``current`` and below ``below`` that is not yanked; pre-releases never count."""
    base, bound = release(current), release(below)
    if base is None or bound is None:
        return None
    taken = [
        (numbers, version)
        for version, files in releases.items()
        if (numbers := release(version)) is not None
        and base < numbers < bound
        and not all(file.get("yanked") for file in files)
    ]
    return max(taken)[1] if taken else None


def releases_on_pypi() -> dict[str, list[dict[str, Any]]]:
    """Every release of the package on PyPI, with its files, from its JSON API."""
    with urllib.request.urlopen(PYPI_URL, timeout=30) as response:
        found: dict[str, list[dict[str, Any]]] = json.load(response)["releases"]
    return found


def add_fragment(version: str, was: str, root: Path = ROOT) -> None:
    """Add the changelog fragment for moving the lock from ``was`` to ``version``."""
    fragment = root / "changelog.d" / f"data-driven-router-{version.replace('.', '-')}.changed.md"
    fragment.write_text(FRAGMENT.format(version=version, was=was) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="print the locked version, the bound and the newest")
    parser.add_argument("--verify", metavar="VERSION", help="fail unless uv.lock holds this version")
    args = parser.parse_args(argv)
    current = locked(LOCK.read_text(encoding="utf-8"))
    if args.verify:
        if current == args.verify:
            return 0
        print(f"::error::uv.lock holds {DIST} {current}, not {args.verify}")
        return 1
    below = ceiling(PYPROJECT.read_text(encoding="utf-8"))
    latest = newest(releases_on_pypi(), current, below)
    if args.check:
        print(f"locked {current}, allowed below {below}, newest to take on PyPI {latest or 'none'}")
        return 0
    if latest is None:
        return 0
    add_fragment(latest, current)
    print(latest)
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as out:
            out.write(f"version={latest}\nwas={current}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
