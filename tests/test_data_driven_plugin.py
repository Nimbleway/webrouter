"""The data-driven router web-router depends on: ``webrouter-data-driven``, served by its entry point.

Its own repository tests what it decides; here it must meet the plugin contract, resolve as ``router="data-driven"``
and be the version ``uv.lock`` holds, inside the range ``pyproject.toml`` allows, so a bump pull request that moves
the lock moves what CI runs.
"""

from __future__ import annotations

import importlib.util
import re
import tomllib
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest
from webrouter_data_driven import DataDrivenRouter

from web_router import WebRouter
from web_router.constants_data_driven import DATA_DRIVEN_DIST, DATA_DRIVEN_ROUTER_NAME
from web_router.routing import registry
from web_router.routing.plugin_router import PluginRouter
from web_router.routing.plugin_testing import check_router_plugin
from web_router.routing.registry import available_routers, is_builtin, is_plugin
from web_router.routing.router_methods import is_shipped, router_methods

ROOT = Path(__file__).parents[1]


def _locked() -> str:
    dependencies = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    ranges = [d for d in dependencies if re.fullmatch(rf"{DATA_DRIVEN_DIST}>=\S+,<\S+", d)]
    assert len(ranges) == 1, f"pyproject.toml allows a range of {DATA_DRIVEN_DIST}, once, in the base dependencies"
    packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    (version,) = [p["version"] for p in packages if p["name"] == DATA_DRIVEN_DIST]
    return str(version)


@pytest.mark.parametrize("config", [{}, {"browse": True}])
def test_the_package_meets_the_router_plugin_contract(config: dict[str, Any]) -> None:
    decisions = check_router_plugin(DataDrivenRouter, config)
    assert all(decision.reason.startswith("data-driven ") for decision in decisions.values())


def test_data_driven_resolves_through_the_entry_point() -> None:
    assert DATA_DRIVEN_ROUTER_NAME in available_routers()
    assert is_plugin(DATA_DRIVEN_ROUTER_NAME) and not is_builtin(DATA_DRIVEN_ROUTER_NAME)
    with WebRouter(router=DATA_DRIVEN_ROUTER_NAME, router_config={"prefer": "cheap"}) as router:
        assert isinstance(router._owned_router, PluginRouter)
        plan = router.plan("who won the 2022 world cup")
    assert plan.decision.router == DATA_DRIVEN_ROUTER_NAME
    assert plan.decision.reason is not None and plan.decision.reason.startswith(f"data-driven {_locked()}: ")
    assert metadata.version(DATA_DRIVEN_DIST) == _locked() == DataDrivenRouter().describe()["version"]


def test_it_counts_as_web_routers_own_router() -> None:
    """MCP says it runs in this process, and ``web_run`` describes only the methods it can pick."""
    assert is_shipped(DATA_DRIVEN_ROUTER_NAME)
    assert router_methods(DATA_DRIVEN_ROUTER_NAME, {}) == {"search", "extract", "research"}
    assert "browse" in router_methods(DATA_DRIVEN_ROUTER_NAME, {"browse": True})


def test_only_the_package_serves_data_driven() -> None:
    """No copy of the router is left in web-router: the name, the factory and the object all come from the package."""
    assert DATA_DRIVEN_ROUTER_NAME not in registry._BUILTIN_ROUTERS
    assert importlib.util.find_spec("web_router.routing.data_driven") is None
    [entry] = [e for e in metadata.entry_points(group="webrouter.routers") if e.name == DATA_DRIVEN_ROUTER_NAME]
    assert entry.dist is not None and entry.dist.metadata["Name"] == DATA_DRIVEN_DIST
    assert entry.load().__module__.split(".")[0] == "webrouter_data_driven"
    with WebRouter(router=DATA_DRIVEN_ROUTER_NAME) as router:
        assert isinstance(router._owned_router, PluginRouter)
        assert type(router._owned_router.plugin).__module__.split(".")[0] == "webrouter_data_driven"


@pytest.mark.parametrize("config", [{}, {"browse": True}])
def test_every_method_it_picks_is_one_web_run_lists(config: dict[str, Any]) -> None:
    """``router_methods`` keeps its own table of the package's methods: a release that picks another one fails here."""
    listed = router_methods(DATA_DRIVEN_ROUTER_NAME, config)
    decisions = check_router_plugin(DataDrivenRouter, config).values()
    picked = {tool for decision in decisions for tool in decision.tools or ()}
    assert picked and picked <= listed
