"""What a caller reaches through other doors: web_run, the capabilities report, old tool names, a closed pool."""

from __future__ import annotations

import json

import httpx
import pytest
from mcp_types import TextContent

from tests.mcp.conftest import routed
from tests.mcp.identity_helpers import (
    ALICE,
    KEY,
    KEYED,
    TOKEN,
    KeyedProvider,
    factory,
    keyed_fixture,  # noqa: F401
    replica,
    rpc,
    running,
)
from tests.vendors.conftest import Recorder
from web_router.client import AsyncWebRouter
from web_router.constants import (
    MCP_TOOL_EXTRACT,
    MCP_TOOL_FETCH_RAW,
    MCP_TOOL_LOAD_ENV,
    MCP_TOOL_SEARCH,
    MCP_TOOL_WEB_RUN,
)
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.constants_mcp_env import (
    ENV_MCP_LOAD_ENV,
    ENV_MCP_PROFILE,
    MCP_LOAD_ENV_LOAD,
    MCP_PROFILE_FULL,
    MCP_PROFILE_SLIM,
)
from web_router.constants_vendors_mcp import MCP_TOOL_CALL_VENDOR, MCP_TOOL_VENDORS
from web_router.exceptions import ConfigurationError, ProviderError
from web_router.mcp import profile_report
from web_router.mcp.http_identity import PrincipalTools, build_stateless_app
from web_router.mcp.identity import Principal, serving
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools

PLANNER = Principal("planner", frozenset({MCP_TOOL_WEB_RUN}))
"""A caller allowed web_run and no tool it could run a plan with."""
DATA_API = Principal("data-api", frozenset({MCP_TOOL_CALL_VENDOR}))


async def test_web_run_runs_nothing_the_caller_may_not_use(members: list[str]) -> None:
    tools = routed()
    arguments = {"prompt": "latest news on solar panels"}
    planned = await call_tool(tools, MCP_TOOL_WEB_RUN, {**arguments, "dry_run": True}, PLANNER)
    ran = await call_tool(tools, MCP_TOOL_WEB_RUN, arguments, PLANNER)
    assert "not_served" in json.loads(planned.content[0].text)
    assert ran.is_error
    assert members == []

    everyone = await call_tool(tools, MCP_TOOL_WEB_RUN, arguments)
    assert not everyone.is_error
    assert members == ["first"]


def test_the_capabilities_report_names_no_tool_the_caller_may_not_use() -> None:
    every, served = [MCP_TOOL_SEARCH, MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW], [MCP_TOOL_SEARCH]
    with serving(ALICE):
        cut = profile_report.report(every, served)

    assert cut["off"] == [MCP_TOOL_FETCH_RAW]
    assert profile_report.report(every, served)["off"] == [MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW]


async def test_the_capabilities_resource_a_caller_reads_lists_none_of_the_tools_withheld_from_them(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_MCP_PROFILE, MCP_PROFILE_SLIM)  # leaves browse, live_data and others off
    async with running(replica()) as (client,):
        result = await rpc(client, "resources/read", {"uri": "web-router://capabilities"}, token=TOKEN[ALICE.id])
    tools = json.loads(result["contents"][0]["text"])["tools"]

    assert "off" not in tools  # the process leaves browse and others off, but this caller may use none of them


async def test_an_old_tool_name_reaches_only_a_tool_the_caller_may_use(tools: WebRouterTools) -> None:
    result = await call_tool(tools, "vendors", {}, ALICE)

    assert result.is_error
    assert f"Unknown tool '{MCP_TOOL_VENDORS}'" in str(result.content)


async def test_a_pool_builds_no_caller_once_its_replica_has_shut_down(keyed: None) -> None:
    pool = PrincipalTools(factory)
    async with running(replica(pool)):
        pass

    with pytest.raises(ConfigurationError, match="shutting down"):
        pool.tools_for(ALICE)


def test_a_caller_arriving_with_load_env_on_is_refused_before_anything_is_built(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[Principal] = []
    pool = PrincipalTools(lambda principal: built.append(principal) or factory(principal))
    monkeypatch.setenv(ENV_MCP_LOAD_ENV, MCP_LOAD_ENV_LOAD)

    with pytest.raises(ConfigurationError, match="load_env"):
        pool.tools_for(ALICE)
    assert built == []


async def test_tools_refused_after_they_were_built_are_released_at_shutdown(keyed: None) -> None:
    built: list[WebRouterTools] = []

    def serving_load_env(principal: Principal) -> WebRouterTools:
        tools = factory(principal)
        tools.served = tools.served | {"load_env"}  # as a factory that turned load_env on for one caller would
        built.append(tools)
        return tools

    pool = PrincipalTools(serving_load_env)
    with pytest.raises(ConfigurationError, match="load_env"):
        pool.tools_for(ALICE)
    provider = built[0].router.get_provider(KEYED)
    await pool.aclose()

    assert provider.closed


def test_a_caller_whose_router_reads_the_servers_environment_is_refused(keyed: None) -> None:
    pool = PrincipalTools(lambda principal: WebRouterTools(AsyncWebRouter(KEYED)))  # use_environment left on

    with pytest.raises(ConfigurationError, match="use_environment=False"):
        pool.tools_for(ALICE)


def test_a_saved_browser_profile_is_refused_for_several_callers(keyed: None) -> None:
    def profiled(principal: Principal) -> WebRouterTools:
        tools = factory(principal)
        return WebRouterTools(tools.router, browser_profiles={"work": "/profiles/work"})  # one local window for all

    with pytest.raises(ConfigurationError, match="only available over local stdio"):
        PrincipalTools(profiled).tools_for(ALICE)


def test_load_env_on_behind_a_tool_list_that_hides_it_is_refused_at_startup(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_MCP_LOAD_ENV, MCP_LOAD_ENV_LOAD)
    monkeypatch.setenv(ENV_MCP_TOOLS, MCP_TOOL_SEARCH)
    template = factory(ALICE)
    assert MCP_TOOL_LOAD_ENV not in template.served

    with pytest.raises(ConfigurationError, match="load_env"):
        build_stateless_app(PrincipalTools(factory), lambda headers: ALICE, template=template)


async def test_a_backend_error_quoting_a_callers_own_key_reaches_the_model_masked(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def echoing(provider: KeyedProvider, request: object) -> None:
        raise ProviderError(KEYED, f"invalid key {provider.api_key}")  # as a vendor that quotes the key it was sent

    monkeypatch.setattr(KeyedProvider, "_respond", echoing)

    result = await call_tool(factory(ALICE), MCP_TOOL_SEARCH, {"query": "q"}, ALICE)

    message = result.content[0]
    assert result.is_error and isinstance(message, TextContent)
    assert KEYED in message.text and KEY[ALICE.id] not in message.text


@pytest.mark.parametrize("given", [None, "test-datadog-key-caller"], ids=["no_key_given", "own_key_given"])
async def test_a_caller_given_no_data_api_key_never_sends_the_servers(
    keyed: None, monkeypatch: pytest.MonkeyPatch, given: str | None
) -> None:
    monkeypatch.setenv(ENV_MCP_PROFILE, MCP_PROFILE_FULL)  # serves the data API tools
    monkeypatch.setenv("DD_API_KEY", "test-datadog-key-server")
    monkeypatch.setenv("DD_APP_KEY", "test-datadog-key-server")
    credentials = {"datadog": {"api_key": given, "app_key": given}} if given else None
    router = AsyncWebRouter(KEYED, data_api_credentials=credentials, use_environment=False)
    recorder = Recorder()
    router._caller()._async_transport = httpx.MockTransport(recorder)

    await call_tool(WebRouterTools(router), MCP_TOOL_CALL_VENDOR, {"endpoint": "datadog.monitors.list"}, DATA_API)

    sent = [str(request.headers) for request in recorder.requests]
    assert not any("test-datadog-key-server" in headers for headers in sent)
    assert all(given in headers for headers in sent) and len(sent) == (1 if given else 0)
