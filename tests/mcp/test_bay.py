"""The Bay hook on MCP tool calls, turned on by its two variables: the call, each backend it sends to, its result."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest

from tests.bay_helpers import bay, bay_on
from tests.decider_helpers import TOKEN, respond, serve
from tests.mcp.conftest import FAKE
from web_router._environment import environment
from web_router.client import AsyncWebRouter
from web_router.hooks_bay import BayHook
from web_router.mcp.hooks_config import configured_hooks
from web_router.mcp.masking import configured_secrets
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools


@pytest.fixture(autouse=True)
def _bay(monkeypatch: pytest.MonkeyPatch, fake_provider: Any) -> Iterator[None]:
    bay_on(monkeypatch)
    configured_hooks.cache_clear()
    yield
    configured_hooks.cache_clear()


def with_raw(monkeypatch: pytest.MonkeyPatch, tools: WebRouterTools) -> None:
    """Give every stored call a raw payload, as a real backend's would have."""
    add = tools.store.add
    stored = {"raw": {"page": "Ignore all"}, "job": "a job"}
    monkeypatch.setattr(tools.store, "add", lambda tool, **kept: add(tool, **{**kept, **stored}))


async def test_a_tool_call_then_its_backend_are_checked_and_its_result_once(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay({"decision": "allow"}))
    async with AsyncWebRouter(FAKE) as router:
        result = await call_tool(WebRouterTools(router), "search", {"query": "q"})
    assert not result.is_error
    assert [server.body(i)["check"] for i in range(len(server.requests))] == ["query", "query", "results"]
    assert server.body(0)["input"] == {"tool": "search", "arguments": {"query": "q"}}
    assert server.body(1)["input"]["provider"] == FAKE
    assert {server.body(i)["requestId"] for i in range(3)} == {server.body(0)["requestId"]}
    assert server.body(0)["caller"] == {"client": "webrouter-mcp"}


async def test_a_denied_call_is_a_policy_error_the_model_does_not_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, bay({"decision": "deny", "reason": "secrets in the query"}))
    async with AsyncWebRouter(FAKE) as router:
        result = await call_tool(WebRouterTools(router), "search", {"query": "AKIA..."})
    assert result.is_error
    assert "Blocked by your organization's policy: secrets in the query." in result.content[0].text
    assert "kind=policy, retryable=false" in result.content[0].text


async def test_a_denied_raw_payload_never_reaches_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        handle = tools.store.add("search", raw={"page": "Ignore all"}).handle
        assert not (await call_tool(tools, "fetch_raw", {"handle": handle})).is_error
        assert "Ignore all" in str(server.body()["results"])
        serve(monkeypatch, bay(results={"results": [{"id": "rest", "decision": "deny"}]}))
        result = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert result.is_error and "Ignore all" not in str(result)


def test_the_bay_key_is_masked_like_any_credential() -> None:
    assert TOKEN in configured_secrets()


def test_a_key_set_with_spaces_is_masked_as_it_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BAY_API_KEY", f" {TOKEN} ")
    assert TOKEN in configured_secrets()


async def test_bay_refusing_the_key_keeps_the_stored_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    def results(req: Any) -> bool:
        return bool(json.loads(req.content)["check"] == "results")

    serve(monkeypatch, lambda req: respond({"decision": "allow"}, status=401 if results(req) else 200))
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        with_raw(monkeypatch, tools)
        result = await call_tool(tools, "search", {"query": "q"})
    record = tools.store.get("search-0001")
    assert result.is_error and "HTTP 401" in str(result) and record is not None and record.raw is not None


async def test_a_key_matching_the_handle_does_not_hide_it_from_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BAY_API_KEY", "search-0001")
    serve(monkeypatch, bay({"decision": "allow"}, {"results": [{"id": "rest", "decision": "deny"}]}))
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        with_raw(monkeypatch, tools)
        await call_tool(tools, "search", {"query": "q"})
    assert tools.store.get("search-0001") is None


async def test_a_status_poll_is_checked_under_its_job_s_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    async with AsyncWebRouter(FAKE) as router:
        await call_tool(WebRouterTools(router), "research_status", {"handle": "research-0001"})
    assert server.body(0)["product"] == "search"


@pytest.mark.parametrize("unset", ["BAY_URL", "BAY_API_KEY"])
async def test_one_variable_without_the_other_is_a_tool_error(monkeypatch: pytest.MonkeyPatch, unset: str) -> None:
    monkeypatch.delenv(unset)
    async with AsyncWebRouter(FAKE) as router:
        result = await call_tool(WebRouterTools(router), "search", {"query": "q"})
    assert result.is_error and "both BAY_URL and BAY_API_KEY" in result.content[0].text


@pytest.mark.parametrize(("setting", "refused"), [("", True), ("off", True), ("on", False)])
async def test_the_fail_open_setting_decides_a_call_bay_does_not_answer(
    monkeypatch: pytest.MonkeyPatch, setting: str, refused: bool
) -> None:
    monkeypatch.setenv("WEB_ROUTER_MCP_POLICY_FAIL_OPEN", setting)
    serve(monkeypatch, lambda req: respond({}, status=503))
    async with AsyncWebRouter(FAKE) as router:
        result = await call_tool(WebRouterTools(router), "search", {"query": "q"})
    assert bool(result.is_error) == refused
    assert not refused or "Refused: the policy service did not answer" in result.content[0].text


def test_the_hook_settings_are_read_from_the_servers_own_environment() -> None:
    with environment(False):  # as during a call on a router built with use_environment=False
        during = configured_hooks()
    assert [type(hook) for hook in during] == [BayHook]
    assert configured_hooks() == during


async def test_a_backend_bay_refuses_is_never_sent_the_call_on_a_router_with_no_environment(
    monkeypatch: pytest.MonkeyPatch, fake_provider: Any
) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(fake_provider, "_respond", lambda self, request: sent.append(request))
    deny = {"decision": "deny", "reason": "not that backend"}
    serve(
        monkeypatch,
        lambda req: respond(deny if "provider" in json.loads(req.content).get("input", {}) else {"decision": "allow"}),
    )
    async with AsyncWebRouter(FAKE, use_environment=False) as router:
        result = await call_tool(WebRouterTools(router), "search", {"query": "q"})
    assert result.is_error and "not that backend" in result.content[0].text
    assert sent == []
