"""Two callers alternating across stateless replicas: each sees and runs only their tools, keys and handles."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.mcp.identity_helpers import (
    ALICE,
    BOB,
    CALLS,
    HANDSHAKE,
    KEY,
    KEYED,
    MODERN,
    KeyedProvider,
    call,
    factory,
    replica,
    running,
    tool_names,
)
from web_router.constants import MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW, MCP_TOOL_SEARCH
from web_router.constants_mcp_http import MCP_HTTP_PATH
from web_router.mcp.http_identity import PrincipalTools
from web_router.registry import register_provider, unregister_provider


@pytest.fixture(autouse=True)
def keyed(fake_extract_provider: object, http_switches: None) -> Iterator[None]:
    register_provider(KEYED, KeyedProvider)
    CALLS.clear()
    yield
    unregister_provider(KEYED)


@pytest.mark.parametrize("version", [HANDSHAKE, MODERN])
async def test_callers_alternating_across_replicas_list_and_run_only_their_own(version: str) -> None:
    async with running(replica(), replica()) as (first, second):
        for client, principal in [(first, ALICE), (second, BOB), (second, ALICE), (first, BOB)]:
            assert await tool_names(client, principal, version) == principal.tools
            failed, payload = await call(client, principal, MCP_TOOL_SEARCH, version, query=principal.id)
            assert not failed, payload

    assert [(KEY[p.id], p.id) for p in (ALICE, BOB, ALICE, BOB)] == CALLS  # each call with its caller's key only


async def test_a_tool_a_caller_may_not_use_is_refused_as_one_the_server_lacks() -> None:
    async with running(replica()) as (client,):
        failed, text = await call(client, ALICE, MCP_TOOL_EXTRACT, urls=["https://example.com"], provider="fake")
        allowed, _ = await call(client, BOB, MCP_TOOL_EXTRACT, urls=["https://example.com"], provider="fake")

    assert failed
    assert f"Unknown tool '{MCP_TOOL_EXTRACT}'" in text
    assert MCP_TOOL_EXTRACT not in text.split("serves:")[1]  # the refusal names only the caller's own tools
    assert not allowed


async def test_one_callers_handle_is_unknown_to_another() -> None:
    async with running(replica()) as (client,):
        _, searched = await call(client, ALICE, MCP_TOOL_SEARCH, query="mine")
        stolen, text = await call(client, BOB, MCP_TOOL_FETCH_RAW, handle=searched["handle"])
        owned, _ = await call(client, ALICE, MCP_TOOL_FETCH_RAW, handle=searched["handle"])

    assert stolen
    assert "Unknown handle" in text
    assert not owned


async def test_a_handle_needs_the_replica_that_issued_it() -> None:
    """The affinity exception: handles, jobs and browsers live where they were made."""
    async with running(replica(), replica()) as (first, second):
        _, searched = await call(client := first, ALICE, MCP_TOOL_SEARCH, query="here")
        await call(second, ALICE, MCP_TOOL_SEARCH, query="there")  # the second replica's store has issued one too
        elsewhere, text = await call(second, ALICE, MCP_TOOL_FETCH_RAW, handle=searched["handle"])
        here, _ = await call(client, ALICE, MCP_TOOL_FETCH_RAW, handle=searched["handle"])

    assert elsewhere
    assert "Unknown handle" in text
    assert not here


async def test_a_request_naming_no_caller_is_refused_before_anything_is_built() -> None:
    built: list[str] = []
    pool = PrincipalTools(lambda principal: built.append(principal.id) or factory(principal))
    async with running(replica(pool)) as (client,):
        response = await client.post(MCP_HTTP_PATH, json={})

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert built == []


async def test_each_caller_gets_tools_of_their_own_built_once_and_released_at_shutdown() -> None:
    pool = PrincipalTools(factory)
    async with running(replica(pool)) as (client,):
        for principal in (ALICE, BOB, ALICE):
            await call(client, principal, MCP_TOOL_SEARCH, query="q")
        alice, bob = pool.tools_for(ALICE), pool.tools_for(BOB)
        providers = [tools.router.get_provider(KEYED) for tools in (alice, bob)]

    assert alice is not bob
    assert alice.store is not bob.store and alice.browsers is not bob.browsers and alice.budget is not bob.budget
    assert all(provider.closed for provider in providers)


async def test_the_apps_lifespan_runs_through_the_caller_check() -> None:
    """Uvicorn sends ``lifespan`` to the app ``build_stateless_app`` returns, so the caller check must pass it on."""
    inbox = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])
    sent: list[str] = []

    async def receive() -> dict[str, str]:
        return next(inbox)

    async def send(message: dict[str, str]) -> None:
        sent.append(message["type"])

    await replica()({"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, receive, send)

    assert sent == ["lifespan.startup.complete", "lifespan.shutdown.complete"]
