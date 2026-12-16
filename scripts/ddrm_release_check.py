"""What PyPI says about a ``webrouter-ddrm`` version to release: ``python scripts/ddrm_release_check.py 0.2.1``.

Exits non-zero unless the version is above every one published, since a fresh install takes the highest. Otherwise
prints each published ``webrouter`` whose range accepts it, for the release workflow to route with. Any answer from
PyPI it can't read stops the release.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

import httpx
from packaging.requirements import Requirement
from packaging.version import Version

PACKAGE = "webrouter-ddrm"


def pypi(path: str) -> dict[str, Any]:
    """PyPI's JSON for ``path``; no releases for a project it doesn't have yet."""
    response = httpx.get(f"https://pypi.org/pypi/{path}/json", timeout=30)
    if response.status_code == httpx.codes.NOT_FOUND:
        return {"releases": {}}
    response.raise_for_status()
    data: dict[str, Any] = response.json()
    return data


def accepting(version: str, fetch: Callable[[str], dict[str, Any]] = pypi) -> list[str]:
    """The published ``webrouter`` versions that would install ``version``.

    Raises:
        ValueError: when ``version`` is not above every published one.
    """
    highest = max(map(Version, fetch(PACKAGE)["releases"]), default=None)
    if highest is not None and Version(version) <= highest:
        raise ValueError(f"{version} is not above {highest}, the highest {PACKAGE} on PyPI")
    found = []
    for candidate, files in fetch("webrouter")["releases"].items():
        if not files or all(file["yanked"] for file in files):
            continue
        wanted = map(Requirement, fetch(f"webrouter/{candidate}")["info"]["requires_dist"] or ())
        if any(r.name == PACKAGE and r.marker is None and version in r.specifier for r in wanted):
            found.append(candidate)
    return found


if __name__ == "__main__":
    try:
        print("\n".join(accepting(sys.argv[1])))
    except ValueError as exc:
        sys.exit(f"::error::{exc}")
