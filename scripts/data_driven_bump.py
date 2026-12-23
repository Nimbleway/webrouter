"""Describe the scheduled bump's move of the locked ``webrouter-data-driven``, for its workflow.

The data-driven router ships as its own package. ``pyproject.toml`` allows a range of its releases, so a fresh install
takes the newest one; ``uv.lock`` holds the one CI tests. The workflow reads the locked version, runs
``uv lock --upgrade-package webrouter-data-driven`` (uv picks the newest release the range allows), then calls this
with the version it read. When the lock moved, this adds a changelog fragment and prints the new version (also to
``$GITHUB_OUTPUT`` as ``version=`` and ``was=``); when it did not, it prints nothing and changes nothing.

    uv run --no-project python -m scripts.data_driven_bump --locked      # print the locked version
    uv run --no-project python -m scripts.data_driven_bump --was 0.2.0   # after uv lock: describe the move from 0.2.0
"""

from __future__ import annotations

import argparse
import os
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "uv.lock"
DIST = "webrouter-data-driven"
FRAGMENT = (
    "The locked and tested `webrouter-data-driven` is now {version} (was {was}); the requirements files install it."
)


def locked(text: str) -> str:
    """The version ``uv.lock``'s text holds; exactly one, or ``ValueError``."""
    found = [package["version"] for package in tomllib.loads(text).get("package", []) if package["name"] == DIST]
    if len(found) != 1:
        raise ValueError(f"expected one {DIST} package in uv.lock, found {len(found)}")
    return str(found[0])


def add_fragment(version: str, was: str, root: Path = ROOT) -> None:
    """Add the changelog fragment for moving the lock from ``was`` to ``version``."""
    fragment = root / "changelog.d" / f"data-driven-router-{version.replace('.', '-')}.changed.md"
    fragment.write_text(FRAGMENT.format(version=version, was=was) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--locked", action="store_true", help="print the locked version")
    mode.add_argument("--was", metavar="VERSION", help="the version locked before uv lock moved it")
    args = parser.parse_args(argv)
    current = locked(LOCK.read_text(encoding="utf-8"))
    if args.locked:
        print(current)
        return 0
    if current == args.was:
        return 0
    add_fragment(current, args.was)
    print(current)
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as out:
            out.write(f"version={current}\nwas={args.was}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
