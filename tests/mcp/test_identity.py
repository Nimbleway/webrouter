"""The caller's guards: what a principal may see and run, resolution that fails closed, no process-wide tools."""

from __future__ import annotations

from types import SimpleNamespace

import anyio
import pytest

from tests.mcp.identity_helpers import ALICE, TOKEN, factory, keyed_fixture, replica, running, tool_names  # noqa: F401
from web_router.constants import MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW, MCP_TOOL_SEARCH
from web_router.constants_mcp_identity import MCP_PRINCIPAL_SCOPE_KEY
from web_router.exceptions import ConfigurationError
from web_router.mcp.http_identity import PrincipalTools, build_stateless_app, principal_of
from web_router.mcp.identity import Principal
from web_router.mcp.tools import WebRouterTools


@pytest.mark.parametrize("tool", [MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW], ids=["not allowed", "allowed, not served"])
def test_a_refusal_names_only_the_tools_the_caller_may_use(tool: str) -> None:
    with pytest.raises(ValueError, match=f"Unknown tool '{tool}'") as refused:
        ALICE.check(tool, [MCP_TOOL_SEARCH, MCP_TOOL_EXTRACT])

    assert str(refused.value).endswith(f"serves: {MCP_TOOL_SEARCH}.")


def test_a_request_with_no_resolved_caller_fails_closed() -> None:
    with pytest.raises(ConfigurationError):
        principal_of(SimpleNamespace(request=None))  # type: ignore[arg-type]


def test_the_resolved_caller_is_read_from_the_request() -> None:
    context = SimpleNamespace(request=SimpleNamespace(scope={MCP_PRINCIPAL_SCOPE_KEY: ALICE}))

    assert principal_of(context) is ALICE  # type: ignore[arg-type]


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
