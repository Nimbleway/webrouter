"""Move the locked ``webrouter-data-driven`` to its newest release on PyPI, for the scheduled bump workflow.

The data-driven router ships as its own package. ``pyproject.toml`` allows a range of its releases, so a fresh install
takes the newest one; ``uv.lock`` holds the one CI tests. This reads the locked version, the range and PyPI's newest
release; when PyPI has a newer one inside the range it adds a changelog fragment and prints the new version (also to
``$GITHUB_OUTPUT`` as ``version=``). The workflow then moves ``uv.lock`` and the requirements files and opens the pull
request. With nothing newer it prints nothing and changes nothing.

    uv run python -m scripts.data_driven_bump            # bump when PyPI has a newer release
    uv run python -m scripts.data_driven_bump --check    # print the locked version, the range and PyPI's newest
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
import urllib.request
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"
LOCK = ROOT / "uv.lock"
DIST = "webrouter-data-driven"
PYPI_URL = f"https://pypi.org/pypi/{DIST}/json"
RANGE = re.compile(rf'"{DIST}>=(?P<low>[^,"]+),<(?P<high>[^,"]+)"')
RELEASE = re.compile(r"\d+(\.\d+)*")
FRAGMENT = "The data-driven router is now `webrouter-data-driven` {version} (was {was})."


class Range(NamedTuple):
    low: str
    high: str


def allowed(text: str) -> Range:
    """The range ``pyproject.toml``'s text allows, ``>=low,<high``; exactly one, or ``ValueError``."""
    found = RANGE.findall(text)
    if len(found) != 1:
        raise ValueError(f"expected one {DIST}>=<low>,<<high> range in pyproject.toml, found {len(found)}")
    return Range(*found[0])


def locked(text: str) -> str:
    """The version ``uv.lock``'s text holds; exactly one, or ``ValueError``."""
    found = [package["version"] for package in tomllib.loads(text).get("package", []) if package["name"] == DIST]
    if len(found) != 1:
        raise ValueError(f"expected one {DIST} package in uv.lock, found {len(found)}")
    return str(found[0])


def release(version: str) -> tuple[int, ...] | None:
    """A final release's numbers; ``None`` for a pre-release or odd version."""
    return tuple(map(int, version.split("."))) if RELEASE.fullmatch(version) else None


def newer(latest: str, current: str, within: Range) -> bool:
    """Whether ``latest`` is a final release above ``current`` that the range allows; a pre-release never is."""
    numbers, base, low, high = release(latest), release(current), release(within.low), release(within.high)
    if None in (numbers, base, low, high):
        return False
    return base < numbers and low <= numbers < high  # type: ignore[operator]


def latest_on_pypi() -> str:
    """PyPI's newest final release of the package: what its JSON API names as the project's version."""
    with urllib.request.urlopen(PYPI_URL, timeout=30) as response:
        return str(json.load(response)["info"]["version"])


def bump(version: str, was: str, root: Path = ROOT) -> None:
    """Add the changelog fragment for moving the lock from ``was`` to ``version``."""
    fragment = root / "changelog.d" / f"data-driven-router-{version.replace('.', '-')}.changed.md"
    fragment.write_text(FRAGMENT.format(version=version, was=was) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="print the locked version, the range and PyPI's newest")
    args = parser.parse_args(argv)
    within = allowed(PYPROJECT.read_text(encoding="utf-8"))
    current, latest = locked(LOCK.read_text(encoding="utf-8")), latest_on_pypi()
    if args.check:
        print(f"locked {current}, allowed >={within.low},<{within.high}, newest on PyPI {latest}")
        return 0
    if not newer(latest, current, within):
        return 0
    bump(latest, current)
    print(latest)
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as out:
            out.write(f"version={latest}\nwas={current}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
