"""What a caller with keys of their own is shown, and that their keys still serve them where nothing lists them."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import validate

from tests.mcp.identity_helpers import ALICE, CALLS, KEY, KEYED, factory, keyed_fixture  # noqa: F401
from web_router.client import AsyncWebRouter
from web_router.constants import (
    ANSWER_ENV_BY_PROVIDER,
    ENV_BROWSER_USE_API_KEY,
    ENV_BY_PROVIDER,
    ENV_EXA_API_KEY,
    ENV_NIMBLE_API_KEY,
    ENV_PERPLEXITY_API_KEY,
    MCP_ARG_PROVIDER,
    MCP_MSG_INSTRUCTIONS_NO_KEYS,
    MCP_RESOURCE_URI,
    MCP_TOOL_ANSWER,
    MCP_TOOL_RESEARCH,
    MCP_TOOL_RESEARCH_STATUS,
    MCP_TOOL_SEARCH,
    PROVIDER_EXA,
    RESEARCH_ENV_BY_PROVIDER,
)
from web_router.constants_live_data import MCP_TOOL_LIVE_DATA_SOURCES
from web_router.constants_mcp_args import MCP_ARG_VENDOR
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.constants_mcp_identity import MCP_MSG_CALLER_BACKENDS
from web_router.constants_mcp_instructions import MCP_MSG_INSTRUCTIONS_NO_KEYS_OPERATOR
from web_router.constants_vendors_mcp import MCP_TOOL_CALL_VENDOR, MCP_TOOL_VENDORS
from web_router.mcp.caller_view import SERVER_SECTIONS, instructions
from web_router.mcp.env_credentials import credential_variables
from web_router.mcp.key_maps import keyless_by_method
from web_router.mcp.resources import read_resource
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.server import call_tool, list_tools
from web_router.mcp.tools import WebRouterTools


@pytest.fixture(autouse=True)
def server_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A key only the server holds, and no other: a key the machine running the tests holds hides a difference."""
    for name in credential_variables():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(ENV_EXA_API_KEY, "test-search-key-server")


def _search(tools: WebRouterTools) -> dict[str, Any]:
    search = next(tool for tool in list_tools(tools, ALICE).tools if tool.name == MCP_TOOL_SEARCH)
    return dict(search.input_schema)


def _listing(tools: WebRouterTools) -> str:
    return json.dumps([tool.model_dump() for tool in list_tools(tools).tools])


def _report(tools: WebRouterTools) -> dict[str, Any]:
    return dict(json.loads(read_resource(tools, MCP_RESOURCE_URI).contents[0].text))


def test_the_stdio_listing_and_report_are_built_from_the_servers_environment_as_before(keyed: None) -> None:
    tools = WebRouterTools(AsyncWebRouter())

    assert {tool.name for tool in list_tools(tools).tools} == {tool.name for tool in tools.list_tools()}
    assert PROVIDER_EXA in _search(tools)["properties"][MCP_ARG_VENDOR]["enum"]
    assert _report(tools).keys() == tools.capabilities().keys() >= set(SERVER_SECTIONS)


def test_a_callers_listing_is_the_same_whatever_keys_the_server_holds(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = factory(ALICE)
    with_key = _listing(tools)
    monkeypatch.delenv(ENV_EXA_API_KEY)

    assert _listing(tools) == with_key
    assert _search(tools)["properties"][MCP_ARG_VENDOR] == {"type": "string"}
    report = _report(tools)
    assert not report.keys() & set(SERVER_SECTIONS)
    assert ENV_EXA_API_KEY not in json.dumps(report) and PROVIDER_EXA not in report[MCP_TOOL_SEARCH]


def test_the_data_api_tools_keep_their_own_vendor_for_a_caller(keyed: None) -> None:
    ours = {tool.name: tool for tool in WebRouterTools(AsyncWebRouter()).list_tools()}
    shown = {tool.name: tool for tool in list_tools(factory(ALICE)).tools}

    for name in (MCP_TOOL_VENDORS, MCP_TOOL_CALL_VENDOR):
        assert shown[name].input_schema["properties"]["vendor"] == ours[name].input_schema["properties"]["vendor"]
        assert MCP_MSG_CALLER_BACKENDS not in (shown[name].description or "")


@pytest.mark.parametrize("served", ["", "search,research,research_status,web_run"], ids=["default", "key_adds_method"])
def test_a_callers_instructions_are_the_same_whatever_keys_the_server_holds_and_name_none_of_them(
    monkeypatch: pytest.MonkeyPatch, served: str
) -> None:
    if served:  # only the research key gives web_run a second method to choose
        monkeypatch.setenv(ENV_MCP_TOOLS, served)
    routing = McpRouting(router="data-driven", router_config={"browse": True})
    tools = WebRouterTools(AsyncWebRouter(use_environment=False), routing=routing)
    monkeypatch.setattr(tools.env, "foreign", lambda: [Path("/elsewhere/.env")])  # a file the server loaded keys from
    for name in (ENV_NIMBLE_API_KEY, ENV_BROWSER_USE_API_KEY):
        monkeypatch.setenv(name, "fake")
    with_key = instructions(tools, remote=True)
    for name in (ENV_EXA_API_KEY, ENV_NIMBLE_API_KEY, ENV_BROWSER_USE_API_KEY):
        monkeypatch.delenv(name)
    without_key = instructions(tools, remote=True)

    assert without_key == with_key
    assert MCP_MSG_INSTRUCTIONS_NO_KEYS not in without_key and MCP_MSG_INSTRUCTIONS_NO_KEYS_OPERATOR not in without_key
    assert not {name for name in credential_variables() if re.search(rf"\b{name}\b", without_key)}
    assert "/elsewhere/.env" not in without_key and "/elsewhere/.env" in tools.instructions(remote=True)


@pytest.mark.parametrize("named", [True, False], ids=["named", "routed_automatically"])
async def test_a_callers_own_unlisted_backend_still_serves_them_with_their_key(keyed: None, named: bool) -> None:
    config: dict[str, Any] = {KEYED: {"api_key": KEY[ALICE.id]}, "auto": {"chain": [KEYED]}}
    tools = WebRouterTools(AsyncWebRouter("auto", provider_config=config, use_environment=False))
    arguments = {"query": "q", **({MCP_ARG_VENDOR: KEYED} if named else {})}
    validate(arguments, _search(tools))  # a client that checks arguments against the schema sends the call
    result = await call_tool(tools, MCP_TOOL_SEARCH, arguments, ALICE)

    assert not result.is_error
    assert [(KEY[ALICE.id], "q")] == CALLS


async def test_a_caller_holding_only_their_own_answer_key_is_offered_answer_and_research_and_can_run_one(
    keyed: None, fake_answer_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_MCP_TOOLS, raising=False)
    monkeypatch.delenv(ENV_PERPLEXITY_API_KEY, raising=False)
    router = AsyncWebRouter(
        provider_config={"perplexity": {"api_key": "test-answer-key-caller"}}, use_environment=False
    )
    tools = WebRouterTools(router)

    listed = {tool.name: tool for tool in list_tools(tools).tools}
    assert {MCP_TOOL_ANSWER, MCP_TOOL_RESEARCH, MCP_TOOL_RESEARCH_STATUS} <= listed.keys()
    answer = listed[MCP_TOOL_ANSWER]
    assert answer.description.endswith(MCP_MSG_CALLER_BACKENDS)
    assert answer.input_schema["properties"][MCP_ARG_VENDOR] == {"type": "string"}  # no empty enum
    result = await call_tool(tools, MCP_TOOL_ANSWER, {"query": "q", MCP_ARG_PROVIDER: "fake"})
    assert not result.is_error and "the answer" in str(result.content)


def test_a_callers_listing_and_report_name_no_server_variable_or_keyed_backend(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_MCP_TOOLS, raising=False)
    monkeypatch.setenv(ENV_PERPLEXITY_API_KEY, "test-answer-key-server")
    tools = WebRouterTools(AsyncWebRouter(use_environment=False))

    shown = json.dumps([tool.model_dump() for tool in list_tools(tools).tools]) + json.dumps(_report(tools))

    maps = [{name: (var,) for name, var in ENV_BY_PROVIDER.items() if var}, ANSWER_ENV_BY_PROVIDER]
    maps.append(RESEARCH_ENV_BY_PROVIDER)
    keyless = {name for names in keyless_by_method().values() for name in names}
    backends = {name for each in maps for name, variables in each.items() if variables} - keyless
    variables = {variable for each in maps for names in each.values() for variable in names}
    assert not {name for name in backends if f'"{name}"' in shown}  # as an enum or report entry
    assert not {variable for variable in variables if re.search(rf"\b{variable}\b", shown)}


async def test_a_caller_naming_a_backend_they_hold_no_key_for_is_refused_alike_whatever_the_server_holds(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = factory(ALICE)

    async def refusals() -> list[str]:
        calls = [call_tool(tools, MCP_TOOL_SEARCH, {"query": "q", MCP_ARG_PROVIDER: name}, ALICE) for name in names]
        return [str((await each).content) for each in calls]

    names = [PROVIDER_EXA, "no-such-backend"]
    with_key = await refusals()
    monkeypatch.delenv(ENV_EXA_API_KEY)

    assert await refusals() == with_key
    assert "no-such-backend" in with_key[1] and not CALLS


async def test_a_callers_live_data_lookup_reads_nothing_of_the_servers_keys(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_MCP_TOOLS, MCP_TOOL_LIVE_DATA_SOURCES)
    monkeypatch.delenv(ENV_NIMBLE_API_KEY, raising=False)
    tools = WebRouterTools(AsyncWebRouter(use_environment=False))
    without_key = await call_tool(tools, MCP_TOOL_LIVE_DATA_SOURCES, {})
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "test-live-key-server")

    assert MCP_TOOL_LIVE_DATA_SOURCES not in str(without_key.content)  # the call ran, rather than being refused
    assert (await call_tool(tools, MCP_TOOL_LIVE_DATA_SOURCES, {})).content == without_key.content
