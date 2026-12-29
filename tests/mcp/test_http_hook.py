"""The HTTP policy hook on MCP tool calls, turned on by its variables."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from tests.bay_helpers import bay_on
from tests.decider_helpers import TOKEN, respond, serve
from tests.http_hook_helpers import BAD, DROP_BAD, URL
from tests.mcp.conftest import FAKE
from web_router.client import AsyncWebRouter
from web_router.exceptions import ConfigurationError
from web_router.hooks_bay import BayHook
from web_router.hooks_http import HttpHook
from web_router.mcp.hooks_config import configured_hooks
from web_router.mcp.masking import configured_secrets
from web_router.mcp.raw_tool import fetch_raw_tool
from web_router.mcp.server import call_tool
from web_router.mcp.shaping import ToolOutput
from web_router.mcp.tools import WebRouterTools


@pytest.fixture(autouse=True)
def _hook(monkeypatch: pytest.MonkeyPatch, fake_provider: Any) -> Iterator[None]:
    monkeypatch.setenv("WEB_ROUTER_MCP_HOOK_URL", URL)
    monkeypatch.setenv("WEB_ROUTER_MCP_HOOK_TOKEN", TOKEN)
    configured_hooks.cache_clear()
    yield
    configured_hooks.cache_clear()


async def _search() -> Any:
    async with AsyncWebRouter(FAKE) as router:
        return await call_tool(WebRouterTools(router), "search", {"query": "q"})


async def test_the_mcp_server_attaches_it_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, lambda request: respond({"decision": "allow"}))
    assert not (await _search()).is_error
    bodies = [server.body(i) for i in range(len(server.requests))]
    assert [(body["event"], body["tool"], body["query"]) for body in bodies] == [
        ("before_call", "search", "q"),  # the tool call
        ("before_call", "search", "q"),  # the backend it sends to
        ("after_call", "search", "q"),
    ]
    assert bodies[-1]["result_urls"]
    assert server.requests[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert TOKEN in configured_secrets()


@pytest.mark.parametrize(("setting", "refused"), [("off", True), ("on", False)])
async def test_the_fail_open_setting_decides_a_call_it_does_not_answer(
    monkeypatch: pytest.MonkeyPatch, setting: str, refused: bool
) -> None:
    monkeypatch.setenv("WEB_ROUTER_MCP_POLICY_FAIL_OPEN", setting)
    serve(monkeypatch, lambda request: respond({}, status=503))
    assert bool((await _search()).is_error) == refused


@pytest.mark.parametrize(("judged", "read"), [({"decision": "allow"}, True), (DROP_BAD, False)])
async def test_fetch_raw_checks_a_result_with_no_policy_decision_yet(
    monkeypatch: pytest.MonkeyPatch, judged: dict[str, Any], read: bool
) -> None:
    late = iter([respond({}, status=503)])

    def reply(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["event"] == "before_call":
            return respond({"decision": "allow"})
        return next(late, None) or respond(judged if body["result_urls"] else {"decision": "allow"})

    async def answered(name: str, arguments: Any) -> ToolOutput:
        if name == "fetch_raw":
            return ToolOutput(await fetch_raw_tool(tools, arguments))
        handle = tools.store.add("extract", raw="r", text="the page").handle
        return ToolOutput({"handle": handle, "documents": [{"url": BAD}]})

    serve(monkeypatch, reply)
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        monkeypatch.setattr(tools, "call", answered)
        assert (await call_tool(tools, "extract", {"urls": [BAD]})).is_error
        record = next(iter(tools.store._records.values()))
        for _ in range(2):
            seen = await call_tool(tools, "fetch_raw", {"handle": record.handle, "text": True})
            assert ("the page" in str(seen)) == read
    assert (not record.unchecked) == read  # passed once, it is not asked about again


def test_it_runs_after_another_hook_the_environment_turns_on(monkeypatch: pytest.MonkeyPatch) -> None:
    bay_on(monkeypatch)
    assert [type(hook) for hook in configured_hooks()] == [BayHook, HttpHook]


def test_a_token_without_a_url_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WEB_ROUTER_MCP_HOOK_URL")
    with pytest.raises(ConfigurationError, match="without WEB_ROUTER_MCP_HOOK_URL"):
        configured_hooks()


def test_the_token_is_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WEB_ROUTER_MCP_HOOK_TOKEN")
    assert [type(hook) for hook in configured_hooks()] == [HttpHook]
