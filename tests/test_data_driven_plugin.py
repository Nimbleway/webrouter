"""The data-driven router web-router depends on: ``webrouter-data-driven``, served by its entry point.

Its own repository tests what it decides; here it must meet the plugin contract, resolve as ``router="data-driven"``
and be the version ``pyproject.toml`` pins, so a bump pull request that moves the pin moves what runs.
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
from web_router.exceptions import ConfigurationError
from web_router.routing import registry
from web_router.routing.plugin_router import PluginRouter
from web_router.routing.plugin_testing import check_router_plugin
from web_router.routing.registry import available_routers, is_builtin, is_plugin
from web_router.routing.router_methods import is_shipped, router_methods

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"


def _pinned() -> str:
    dependencies = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["dependencies"]
    found = [m.group(1) for d in dependencies if (m := re.fullmatch(rf"{DATA_DRIVEN_DIST}==(\S+)", d))]
    assert len(found) == 1, f"pyproject.toml pins {DATA_DRIVEN_DIST} exactly, once, in the base dependencies"
    return found[0]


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
    assert plan.decision.reason is not None and plan.decision.reason.startswith(f"data-driven {_pinned()}: ")
    assert metadata.version(DATA_DRIVEN_DIST) == _pinned() == DataDrivenRouter().describe()["version"]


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


@pytest.mark.parametrize("older", [{"optimize_for": "cost"}, {"prefer": "cheap"}])
def test_a_misspelled_key_is_named_alone_and_the_goal_is_listed_by_its_newer_name(older: dict[str, Any]) -> None:
    with pytest.raises(ConfigurationError) as refused:
        registry.resolve_router(DATA_DRIVEN_ROUTER_NAME, older | {"brwose": True})
    assert str(refused.value).endswith("router_config key(s) 'brwose'; it takes: browse, optimize_for.")


def test_a_factory_needing_the_older_name_is_told_to_pass_the_newer_one() -> None:
    registry.register_router("test-needs-prefer", lambda *, prefer: DataDrivenRouter(prefer=prefer))
    try:
        with pytest.raises(ConfigurationError, match=r"needs the router_config key\(s\) 'optimize_for'"):
            registry.resolve_router("test-needs-prefer", {})
        with pytest.raises(ConfigurationError, match=r"'brwose'; it takes: optimize_for\."):
            registry.resolve_router("test-needs-prefer", {"optimize_for": "cost", "brwose": True})
    finally:
        registry.unregister_router("test-needs-prefer")
