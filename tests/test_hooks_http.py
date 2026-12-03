"""The HTTP policy hook: what it posts, how each decision lands, and that it fails closed."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tests.routing_helpers import MEMBERS, Tool
from web_router import AsyncWebRouter, HookRefusedError
from web_router.exceptions import ConfigurationError
from web_router.hooks import HookedCall
from web_router.hooks_http import HttpHook, without_urls
from web_router.mcp.routing_config import McpRouting
from web_router.types import BrowseResponse, BrowseStep, SearchResponse, SearchResult

URL = "https://policy.example.com/hook"


def _hook(reply: Any, seen: list[dict[str, Any]] | None = None, **kwargs: Any) -> HttpHook:
    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if seen is not None:
            seen.append({**body, "auth": request.headers.get("authorization")})
        answer = reply(body) if callable(reply) else reply
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    return HttpHook(URL, token="t0k", transport=httpx.MockTransport(handle), **kwargs)


def _router(hook: HttpHook) -> AsyncWebRouter:
    return AsyncWebRouter(provider_config={"auto": {"chain": list(MEMBERS)}}, hooks=[hook])


@pytest.mark.parametrize("tool", ["extract"], indirect=True)
async def test_it_posts_the_call_and_the_result_urls(tool: Tool, called: list[str]) -> None:
    seen: list[dict[str, Any]] = []
    await _router(_hook({"decision": "allow"}, seen)).extract(["https://a.test"])
    before, after = seen
    assert before == {
        "schema": 1,
        "event": "before_call",
        "tool": "extract",
        "query": None,
        "urls": ["https://a.test"],
        "auth": "Bearer t0k",
    }
    assert after["event"] == "after_call"
    assert isinstance(after["result_urls"], list)


@pytest.mark.parametrize("tool", ["extract"], indirect=True)
async def test_a_deny_before_the_call_stops_it(tool: Tool, called: list[str]) -> None:
    hook = _hook(lambda body: {"decision": "deny", "reason": "pastebin.com is blocked"})
    with pytest.raises(HookRefusedError, match=r"pastebin\.com is blocked"):
        await _router(hook).extract(["https://pastebin.com/raw/x"])
    assert called == []


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(503),
        httpx.Response(200, text="not json"),
        {"decision": "maybe"},
        ["allow"],
    ],
    ids=["status", "not-json", "unknown-decision", "not-an-object"],
)
@pytest.mark.parametrize("tool", ["search"], indirect=True)
async def test_it_fails_closed(tool: Tool, called: list[str], reply: Any) -> None:
    with pytest.raises(HookRefusedError, match="policy service"):
        await _router(_hook(reply)).search("who won")
    assert called == []


@pytest.mark.parametrize("tool", ["search"], indirect=True)
async def test_fail_open_lets_the_call_through(tool: Tool, called: list[str]) -> None:
    response = await _router(_hook(httpx.Response(503), fail_open=True)).search("who won")
    assert response.provider == "third"


async def test_an_unreachable_service_is_a_refusal() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    hook = HttpHook(URL, transport=httpx.MockTransport(refuse))
    with pytest.raises(HookRefusedError, match="did not answer \\(ConnectError\\)"):
        await hook.before_call(HookedCall("search", "who won", ()))


def _response() -> SearchResponse:
    return SearchResponse(
        provider="third",
        query="who won",
        results=[
            SearchResult(title="ok", url="https://ok.test/a"),
            SearchResult(title="bad", url="https://bad.test/b"),
        ],
        raw={"results": [{"url": "https://bad.test/b"}]},
    )


async def test_filter_drops_the_listed_urls_and_the_raw_payload() -> None:
    hook = _hook({"decision": "filter", "drop_urls": ["https://bad.test/b"]})
    filtered = await hook.after_call(HookedCall("search", "who won", ()), _response())
    assert filtered is not None
    assert [result.url for result in filtered.results] == ["https://ok.test/a"]
    assert filtered.raw is None


async def test_a_filter_without_a_url_list_fails_closed() -> None:
    hook = _hook({"decision": "filter", "drop_urls": "https://bad.test/b"})
    with pytest.raises(HookRefusedError, match="cannot read"):
        await hook.after_call(HookedCall("search", "who won", ()), _response())


def test_nothing_dropped_keeps_the_response() -> None:
    response = _response()
    assert without_urls(response, {"https://elsewhere.test"}) is response


@pytest.mark.parametrize("url", ["http://policy.example.com/hook", "https://policy.example.com/hook?k=1", ""])
def test_the_url_must_be_https_or_loopback_with_nothing_secret(url: str) -> None:
    with pytest.raises(ConfigurationError):
        HttpHook(url)


def test_the_mcp_server_attaches_it_from_the_environment() -> None:
    routing = McpRouting.from_environ({"WEB_ROUTER_MCP_HOOK_URL": URL, "WEB_ROUTER_MCP_HOOK_TOKEN": "t0k"})
    (hook,) = routing.hooks
    assert isinstance(hook, HttpHook) and hook.url == URL
    assert routing.build()._hooks == routing.hooks
    assert "t0k" not in repr(routing)
    assert McpRouting.from_environ({}).hooks == ()


@pytest.mark.parametrize("timeout_s", [float("inf"), float("nan"), 0, -1, True])
def test_the_timeout_must_be_a_positive_finite_number(timeout_s: Any) -> None:
    with pytest.raises(ConfigurationError):
        HttpHook(URL, timeout_s=timeout_s)


async def test_filter_drops_a_browse_step_on_a_listed_page() -> None:
    response = BrowseResponse(
        provider="third",
        task="t",
        steps=[BrowseStep(url="https://ok.test/a"), BrowseStep(url="https://bad.test/b", detail="secret")],
    )
    hook = _hook({"decision": "filter", "drop_urls": ["https://bad.test/b"]})
    seen: list[dict[str, Any]] = []
    asking = _hook({"decision": "allow"}, seen)
    await asking.after_call(HookedCall("browse", "t", ()), response)
    assert seen[0]["result_urls"] == ["https://ok.test/a", "https://bad.test/b"]
    filtered = await hook.after_call(HookedCall("browse", "t", ()), response)
    assert filtered is not None and [step.url for step in filtered.steps] == ["https://ok.test/a"]


async def test_failing_open_logs_that_the_policy_went_unasked(caplog: pytest.LogCaptureFixture) -> None:
    hook = _hook(httpx.Response(503), fail_open=True)
    with caplog.at_level("WARNING", logger="web_router.hooks_http"):
        await hook.before_call(HookedCall("search", "who won", ()))
    assert "HTTP 503" in caplog.text and "unchecked" in caplog.text


async def test_calls_on_one_loop_share_a_connection_pool() -> None:
    clients: set[int] = set()

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"decision": "allow"})

    hook = HttpHook(URL, transport=httpx.MockTransport(handle))
    for _ in range(3):
        await hook.before_call(HookedCall("search", "q", ()))
        clients.add(id(hook._client()))
    assert len(clients) == 1
    await hook.aclose()
