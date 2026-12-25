"""Router plugins found by entry point: the order a name resolves in, building one, and a broken plugin refused."""

from __future__ import annotations

import subprocess
import sys
from importlib import metadata
from typing import Any

import pytest

from tests.routing_plugin_helpers import NAME, PackagedEntry, entry, installed_fixture  # noqa: F401  (fixture)
from web_router import AsyncWebRouter, Budget, WebRouter, available_routers, register_router, unregister_router
from web_router.constants_mcp import ENV_MCP_ROUTER
from web_router.exceptions import ConfigurationError
from web_router.mcp.routing_config import McpRouting
from web_router.routing.optimize_for import OptimizeForRouter
from web_router.routing.plugin_router import PluginRouter

TINY = "tests.routing_plugin_helpers:Tiny"


def test_importing_web_router_loads_no_plugin_code() -> None:
    probe = "import sys, web_router; print('web_router.routing.plugin_router' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "False"


def test_an_installed_plugin_is_listed_and_built_by_name(installed: list[metadata.EntryPoint]) -> None:
    installed.append(entry(NAME, TINY))
    assert NAME in available_routers()
    with WebRouter(router=NAME, router_config={"version": "2.1.0"}) as wr:
        plan = wr.plan("who won the 2022 world cup")
        assert isinstance(wr._owned_router, PluginRouter) and wr._owned_router.version == "2.1.0"
    assert plan.decision.reason == "tiny" and plan.decision.router == NAME


def test_the_plugin_is_shown_the_wire_request_the_remote_router_sends(installed: list[metadata.EntryPoint]) -> None:
    installed.append(entry(NAME, TINY))
    with WebRouter(router=NAME) as wr:
        wr.plan("who won the 2022 world cup", budget=Budget(max_cost_usd=0.5))
        seen = wr._owned_router.plugin.seen  # type: ignore[union-attr]
    assert seen[0]["schema"] == 1 and seen[0]["budget"]["max_cost_usd"] == 0.5
    assert all(isinstance(c["id"], str) and ":" in c["id"] for c in seen[0]["candidates"])


def test_a_built_in_name_is_never_shadowed_by_an_entry_point(installed: list[metadata.EntryPoint]) -> None:
    installed.append(entry("optimize_for", TINY))
    with WebRouter(router="optimize_for", router_config={"optimize_for": "cost"}) as wr:
        assert isinstance(wr._owned_router, OptimizeForRouter)


def test_a_registered_name_wins_over_an_entry_point(installed: list[metadata.EntryPoint]) -> None:
    installed.append(entry(NAME, "no_such_module:Nothing"))
    register_router(NAME, lambda **config: OptimizeForRouter("cost"))
    try:
        with WebRouter(router=NAME) as wr:
            assert isinstance(wr._owned_router, OptimizeForRouter)
    finally:
        unregister_router(NAME)


def test_two_packages_registering_one_name_is_refused(installed: list[metadata.EntryPoint]) -> None:
    installed.extend([entry(NAME, TINY), entry(NAME, "other_package:Router")])
    with pytest.raises(ConfigurationError, match="two installed packages"):
        WebRouter(router=NAME)


def test_one_package_seen_twice_is_no_clash_but_two_packages_are(installed: list[Any]) -> None:
    installed.extend([PackagedEntry(NAME, TINY, "tiny"), PackagedEntry(NAME, "tiny.old:Tiny", "tiny")])
    with WebRouter(router=NAME) as wr:
        assert isinstance(wr._owned_router, PluginRouter)
    installed.append(PackagedEntry(NAME, TINY, "tiny-fork"))
    with pytest.raises(ConfigurationError, match=r"two installed packages .*tiny 1\.0, tiny-fork 1\.0"):
        WebRouter(router=NAME)


def test_a_plugin_that_does_not_import_is_a_configuration_error(installed: list[metadata.EntryPoint]) -> None:
    installed.append(entry(NAME, "no_such_module_for_web_router:Router"))
    for cls in (WebRouter, AsyncWebRouter):
        with pytest.raises(ConfigurationError, match=r"did not import.*ModuleNotFoundError"):
            cls(router=NAME)


def test_a_config_key_the_plugin_does_not_take_is_refused_by_name(installed: list[metadata.EntryPoint]) -> None:
    installed.append(entry("strict-plugin", "webrouter_data_driven:DataDrivenRouter"))
    with pytest.raises(ConfigurationError, match=r"does not take .*'colour'"):
        WebRouter(router="strict-plugin", router_config={"colour": "secret-value"})


def test_a_factory_that_raises_is_named_by_type_never_by_message(installed: list[metadata.EntryPoint]) -> None:
    installed.append(entry(NAME, "tests.routing_plugin_helpers:broken"))
    with pytest.raises(ConfigurationError, match=r"failed to build \(RuntimeError\)") as refused:
        WebRouter(router=NAME, router_config={"api_key": "secret-value"})
    assert "secret-value" not in str(refused.value)


def test_a_plugin_router_is_closed_with_the_web_router(installed: list[metadata.EntryPoint]) -> None:
    installed.append(entry(NAME, TINY))
    wr = WebRouter(router=NAME)
    plugin = wr._owned_router.plugin  # type: ignore[union-attr]
    wr.close()
    assert plugin.closed == 1


def test_the_mcp_server_reports_a_plugin_as_the_operator_s_code(installed: list[metadata.EntryPoint]) -> None:
    installed.append(entry(NAME, TINY))
    section = McpRouting.from_environ({ENV_MCP_ROUTER: NAME}).capabilities(None)
    assert (section["router"], section["router_runs"]) == (NAME, "operator")
