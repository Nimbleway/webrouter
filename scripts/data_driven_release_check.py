"""What PyPI says about a ``webrouter-ddrm`` version to release: ``python scripts/data_driven_release_check.py 0.2.1``.

Exits non-zero unless the version is above every final one published, since a fresh install takes the highest. Otherwise
prints each published ``webrouter`` whose range accepts it, for the release workflow to route with. Any answer from
PyPI it can't read stops the release.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from http import HTTPStatus
from typing import Any
from urllib.error import HTTPError
from urllib.request import urlopen

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

PACKAGE = "webrouter-ddrm"
PYPI_JSON_URL = "https://pypi.org/pypi/{path}/json"
PYPI_TIMEOUT_S = 30


def pypi(path: str) -> dict[str, Any]:
    """PyPI's JSON for ``path``; no releases for a ``webrouter-ddrm`` it doesn't have yet."""
    try:
        with urlopen(PYPI_JSON_URL.format(path=path), timeout=PYPI_TIMEOUT_S) as response:
            data: dict[str, Any] = json.load(response)
    except HTTPError as exc:
        if exc.code != HTTPStatus.NOT_FOUND or path != PACKAGE:
            raise
        return {"releases": {}}
    return data


def accepting(version: str, fetch: Callable[[str], dict[str, Any]] = pypi) -> list[str]:
    """The published ``webrouter`` versions that would install ``version``.

    Raises:
        ValueError: when ``version`` is not above every final release.
    """
    published = map(Version, fetch(PACKAGE)["releases"])
    highest = max((v for v in published if not v.is_prerelease), default=None)
    if highest is not None and Version(version) <= highest:
        raise ValueError(f"{version} is not above {highest}, the highest {PACKAGE} on PyPI")
    found = []
    for candidate, files in fetch("webrouter")["releases"].items():
        if not files or all(file["yanked"] for file in files):
            continue
        wanted = map(Requirement, fetch(f"webrouter/{candidate}")["info"]["requires_dist"] or ())
        if any(canonicalize_name(r.name) == PACKAGE and version in r.specifier for r in wanted):
            found.append(candidate)
    return found


if __name__ == "__main__":
    try:
        print("\n".join(accepting(sys.argv[1])))
    except ValueError as exc:
        sys.exit(f"::error::{exc}")
