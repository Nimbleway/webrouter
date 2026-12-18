"""The caller's guards: what a principal may see and run, resolution that fails closed, no process-wide tools."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import anyio
import pytest

from tests.mcp.identity_helpers import ALICE, CALLS, KEYED, TOKEN, KeyedProvider, factory, replica, running, tool_names
from web_router.constants import MCP_TOOL_EXTRACT, MCP_TOOL_SEARCH
from web_router.constants_mcp_env import ENV_MCP_LOAD_ENV, MCP_LOAD_ENV_LOAD
from web_router.constants_mcp_identity import MCP_PRINCIPAL_SCOPE_KEY
from web_router.exceptions import ConfigurationError
from web_router.mcp.http_identity import PrincipalTools, build_stateless_app, principal_of
from web_router.mcp.identity import LOCAL, Principal
from web_router.mcp.server import call_tool, list_tools
from web_router.mcp.tools import WebRouterTools
from web_router.registry import register_provider, unregister_provider


@pytest.fixture
def keyed(http_switches: None) -> Iterator[None]:
    register_provider(KEYED, KeyedProvider)
    CALLS.clear()
    yield
    unregister_provider(KEYED)


def test_a_principal_with_no_tool_list_allows_every_tool_and_one_with_a_list_only_those() -> None:
    assert LOCAL.allows(MCP_TOOL_EXTRACT)
    assert ALICE.allows(MCP_TOOL_SEARCH)
    assert not ALICE.allows(MCP_TOOL_EXTRACT)


def test_a_refusal_names_only_the_tools_the_caller_may_use() -> None:
    with pytest.raises(ValueError, match="Unknown tool 'extract'") as refused:
        ALICE.check(MCP_TOOL_EXTRACT, [MCP_TOOL_SEARCH, MCP_TOOL_EXTRACT])

    assert str(refused.value).endswith(f"serves: {MCP_TOOL_SEARCH}.")


async def test_stdio_lists_and_runs_every_tool_served(tools: WebRouterTools) -> None:
    names = {tool.name for tool in list_tools(tools).tools}

    assert names == {tool.name for tool in tools.list_tools()}
    assert MCP_TOOL_EXTRACT in names
    assert not (await call_tool(tools, MCP_TOOL_SEARCH, {"query": "q"})).is_error


async def test_a_tool_withheld_from_a_caller_is_neither_listed_nor_run(tools: WebRouterTools) -> None:
    result = await call_tool(tools, MCP_TOOL_EXTRACT, {"urls": ["https://example.com"]}, ALICE)

    assert MCP_TOOL_EXTRACT not in {tool.name for tool in list_tools(tools, ALICE).tools}
    assert result.is_error
    assert "Unknown tool 'extract'" in result.content[0].text


@pytest.mark.parametrize("request_", [None, SimpleNamespace(scope={}), SimpleNamespace(scope={"x": 1})])
def test_a_request_with_no_resolved_caller_fails_closed(request_: object) -> None:
    with pytest.raises(ConfigurationError):
        principal_of(SimpleNamespace(request=request_))  # type: ignore[arg-type]


def test_the_resolved_caller_is_read_from_the_request() -> None:
    context = SimpleNamespace(request=SimpleNamespace(scope={MCP_PRINCIPAL_SCOPE_KEY: ALICE}))

    assert principal_of(context) is ALICE  # type: ignore[arg-type]


def test_the_stateless_app_refuses_to_start_with_load_env_on(keyed: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_LOAD_ENV, MCP_LOAD_ENV_LOAD)

    with pytest.raises(ConfigurationError, match="load_env"):
        build_stateless_app(PrincipalTools(factory), lambda headers: ALICE, template=factory(ALICE))


def test_a_callers_tools_serving_load_env_are_refused(keyed: None, monkeypatch: pytest.MonkeyPatch) -> None:
    pool = PrincipalTools(factory)
    monkeypatch.setenv(ENV_MCP_LOAD_ENV, MCP_LOAD_ENV_LOAD)  # after start-up: the next caller's tools would serve it

    with pytest.raises(ConfigurationError, match="load_env"):
        pool.tools_for(ALICE)


async def test_the_caller_is_resolved_afresh_on_every_request(keyed: None) -> None:
    allowed = {ALICE.id: ALICE}
    app = build_stateless_app(
        PrincipalTools(factory),
        lambda headers: allowed[ALICE.id] if TOKEN[ALICE.id] in headers.get("authorization", "") else None,
        template=factory(ALICE),
    )
    async with running(app) as (client,):
        before = await tool_names(client, ALICE)
        allowed[ALICE.id] = Principal(ALICE.id, frozenset({MCP_TOOL_SEARCH}))  # a tool revoked between two requests
        after = await tool_names(client, ALICE)

    assert before == ALICE.tools
    assert after == {MCP_TOOL_SEARCH}


async def test_a_replica_reaps_idle_browsers_of_every_caller_built_while_it_runs(keyed: None) -> None:
    reaping: list[str] = []

    def reaped(principal: Principal) -> WebRouterTools:
        tools = factory(principal)

        async def reaper() -> None:
            reaping.append(principal.id)
            await anyio.sleep_forever()

        tools.browsers.run_reaper = reaper  # type: ignore[method-assign]
        return tools

    pool = PrincipalTools(reaped)
    async with running(replica(pool)):
        pool.tools_for(ALICE)
        await anyio.sleep(0)

    assert reaping == [ALICE.id]
