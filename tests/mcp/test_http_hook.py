"""The HTTP policy hook on MCP tool calls, turned on by its variables."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import Mock

import pytest

from tests.bay_helpers import bay_on
from tests.decider_helpers import TOKEN, respond, serve
from tests.http_hook_helpers import URL
from tests.mcp.conftest import FAKE
from web_router.client import AsyncWebRouter
from web_router.exceptions import ConfigurationError
from web_router.hooks_bay import BayHook
from web_router.hooks_http import HttpHook
from web_router.mcp.hooks_config import configured_hooks
from web_router.mcp.masking import configured_secrets
from web_router.mcp.server import call_tool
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


async def test_a_failed_tool_call_posts_no_text_of_its_error(
    monkeypatch: pytest.MonkeyPatch, fake_provider: Any
) -> None:
    monkeypatch.setattr(fake_provider, "_respond", Mock(side_effect=RuntimeError("see https://a.test/hidden")))
    server = serve(monkeypatch, lambda request: respond({"decision": "allow"}))
    assert "https://a.test/hidden" in str(await _search())
    last = server.body(len(server.requests) - 1)
    assert (last["event"], last["result_urls"]) == ("after_call", [])
    assert not any(b"hidden" in request.content for request in server.requests)


async def test_a_tool_call_it_denies_posts_nothing_more(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, lambda request: respond({"decision": "deny", "reason": "no"}))
    assert (await _search()).is_error
    assert [server.body(i)["event"] for i in range(len(server.requests))] == ["before_call"]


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
