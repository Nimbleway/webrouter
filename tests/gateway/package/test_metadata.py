"""Package metadata: the gateway pins one library minor, names no private source, and the library stays apart."""

from __future__ import annotations

from importlib.metadata import distribution, entry_points

from packaging.requirements import Requirement
from packaging.version import Version

import web_router
from web_router_gateway.constants import DISTRIBUTION, PROG


def _requirements(name: str) -> list[Requirement]:
    return [Requirement(text) for text in distribution(name).requires or []]


def test_the_gateway_requires_the_running_library_minor() -> None:
    library = next(req for req in _requirements(DISTRIBUTION) if req.name == "webrouter")
    assert "mcp" in library.extras
    running = Version(web_router.__version__)
    pin = f">={running.major}.{running.minor},<{running.major}.{running.minor + 1}"
    hint = f"the library is {running}: set webrouter[mcp]{pin} in gateway/pyproject.toml, then run uv lock"
    assert library.specifier.contains(f"{running.major}.{running.minor}.0", prereleases=True), hint
    assert not library.specifier.contains(f"{running.major}.{running.minor + 1}.0", prereleases=True), hint


def test_the_gateway_names_no_url_or_path_dependency() -> None:
    assert [str(req) for req in _requirements(DISTRIBUTION) if req.url] == []


def test_the_library_does_not_depend_on_the_gateway() -> None:
    assert [req for req in _requirements("webrouter") if req.name == DISTRIBUTION] == []


def test_the_command_is_registered() -> None:
    (script,) = entry_points(group="console_scripts", name=PROG)
    assert script.value == "web_router_gateway.cli:main"


def test_the_gateway_is_apache_2() -> None:
    assert distribution(DISTRIBUTION).metadata["License-Expression"] == "Apache-2.0"
