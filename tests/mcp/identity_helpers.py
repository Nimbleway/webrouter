"""Two callers with their own keys and tools, served by stateless replicas, called over HTTP in process."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import httpx
import pytest

from tests.conftest import FakeProvider
from web_router.client import AsyncWebRouter
from web_router.constants import MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW, MCP_TOOL_SEARCH
from web_router.constants_mcp_http import MCP_HTTP_PATH
from web_router.mcp.http_identity import PrincipalTools, build_stateless_app
from web_router.mcp.identity import Principal
from web_router.mcp.tools import WebRouterTools
from web_router.registry import register_provider, unregister_provider

KEYED = "keyed"
"""A fake search backend that logs the key each call was made with."""

ALICE = Principal("alice", frozenset({MCP_TOOL_SEARCH, MCP_TOOL_FETCH_RAW}))
BOB = Principal("bob", frozenset({MCP_TOOL_SEARCH, MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW}))
CALLERS = {"test-token-alice": ALICE, "test-token-bob": BOB}
TOKEN = {principal.id: token for token, principal in CALLERS.items()}
KEY = {ALICE.id: "test-vendor-key-alice", BOB.id: "test-vendor-key-bob"}
"""Each caller's own backend key, which only their calls may carry."""

HANDSHAKE = "2025-06-18"
MODERN = "2026-07-28"
ENVELOPE = "io.modelcontextprotocol/"

CALLS: list[tuple[str | None, str]] = []
"""``(key, query)`` of every call the keyed backend served."""


class KeyedProvider(FakeProvider):
    name = KEYED

    def _respond(self, request: Any) -> Any:
        CALLS.append((self.api_key, request.query))
        return super()._respond(request).model_copy(update={"raw": {"query": request.query}})


@pytest.fixture(name="keyed")
def keyed_fixture(http_switches: None) -> Iterator[None]:
    """The keyed backend registered for the test, with an empty call log."""
    register_provider(KEYED, KeyedProvider)
    CALLS.clear()
    yield
    unregister_provider(KEYED)


def resolve(headers: Mapping[str, str]) -> Principal | None:
    """The caller a request's bearer token names, read afresh from every request."""
    scheme, _, token = headers.get("authorization", "").partition(" ")
    return CALLERS.get(token) if scheme.lower() == "bearer" else None


def factory(principal: Principal) -> WebRouterTools:
    """A caller's own tools: a router holding their key only, and stores of their own."""
    router = AsyncWebRouter(KEYED, provider_config={KEYED: {"api_key": KEY[principal.id]}}, use_environment=False)
    return WebRouterTools(router, research_wait=0.0, browse_wait=0.0)


def replica(pool: PrincipalTools | None = None) -> Any:
    """One replica: its own pool, the shared resolver and factory, and nothing else in common with another."""
    return build_stateless_app(pool or PrincipalTools(factory), resolve, template=factory(ALICE))


@asynccontextmanager
async def running(*apps: Any) -> AsyncIterator[list[httpx.AsyncClient]]:
    """A client per app, each app's lifespan running, as uvicorn would run it."""
    async with AsyncExitStack() as stack:
        clients = []
        for app in apps:
            served = app.app  # the Starlette app under the principal middleware
            await stack.enter_async_context(served.router.lifespan_context(served))
            transport = httpx.ASGITransport(app=app)
            client = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000")
            clients.append(await stack.enter_async_context(client))
        yield clients


async def rpc(
    client: httpx.AsyncClient, method: str, params: dict[str, Any], *, token: str, version: str = HANDSHAKE
) -> Any:
    """One JSON-RPC request with no session and no ``initialize``, and its result."""
    headers = {
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
        "MCP-Protocol-Version": version,
        "Mcp-Method": method,
        **({"Mcp-Name": params["name"]} if "name" in params else {}),
    }
    if version == MODERN:  # the 2026 wire carries the version and capabilities on every request, not a handshake
        params = {**params, "_meta": {f"{ENVELOPE}protocolVersion": version, f"{ENVELOPE}clientCapabilities": {}}}
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = await client.post(MCP_HTTP_PATH, headers=headers, json=body)
    assert response.status_code == 200, response.text
    assert "mcp-session-id" not in response.headers
    return _message(response)["result"]


def _message(response: httpx.Response) -> dict[str, Any]:
    if response.headers["content-type"].startswith("application/json"):
        return dict(response.json())
    data = [line[len("data:") :] for line in response.text.splitlines() if line.startswith("data:")]
    return dict(json.loads(data[-1]))


async def tool_names(client: httpx.AsyncClient, principal: Principal, version: str = HANDSHAKE) -> set[str]:
    result = await rpc(client, "tools/list", {}, token=TOKEN[principal.id], version=version)
    return {tool["name"] for tool in result["tools"]}


async def call(
    client: httpx.AsyncClient, principal: Principal, name: str, version: str = HANDSHAKE, **arguments: Any
) -> tuple[bool, Any]:
    """``(is_error, payload)``: the payload parsed when the call succeeded, its text when it failed."""
    params = {"name": name, "arguments": arguments}
    result = await rpc(client, "tools/call", params, token=TOKEN[principal.id], version=version)
    text = result["content"][0]["text"]
    failed = bool(result.get("isError"))
    return failed, text if failed else json.loads(text)
