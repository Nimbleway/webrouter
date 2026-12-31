"""The HTTP policy hook: what it posts, how each decision lands, and that it fails closed."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from tests.bay_helpers import TwoResults
from tests.decider_helpers import TOKEN, respond, serve
from tests.http_hook_helpers import BAD, DROP_BAD, URL, hooked_router, policy_service, two_results
from web_router import PolicyError
from web_router.exceptions import ConfigurationError
from web_router.exceptions_policy import PolicyConfigurationError, PolicyUnavailableError
from web_router.hooks import policy_call
from web_router.hooks_http import HttpHook

__all__ = ["two_results"]
pytestmark = pytest.mark.usefixtures("two_results")


def _before(hook: HttpHook, method: str = "search", data: dict[str, Any] | None = None) -> None:
    asyncio.run(hook.before_call(policy_call(method, data or {"query": "who won"})))


def test_it_posts_the_call_and_the_result_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    server = policy_service(monkeypatch)
    with hooked_router() as router:
        response = router.search("is https://a.test down")
    asked = {"schema": 1, "tool": "search", "query": "is https://a.test down", "urls": []}
    assert [server.body(i) for i in range(len(server.requests))] == [
        {**asked, "event": "before_call"},
        {**asked, "event": "after_call", "result_urls": ["https://example.com/0", BAD]},
    ]
    assert {request.headers["authorization"] for request in server.requests} == {f"Bearer {TOKEN}"}
    assert len(response.results) == 2 and response.raw == {"from": "vendor"}


BY_LINE = "HTTPS://a.test\nhttps://b.test/'x\nhttps://c.test."
BY_MARK = "https://a.test/1,https://b.test/1|https://c.test/1;https://d.test/1"


@pytest.mark.parametrize(
    ("data", "query", "urls"),
    [
        ({"urls": ["https://a.test", "https://b.test"]}, None, ["https://a.test", "https://b.test"]),
        ({"task": "read it", "start_url": "https://a.test"}, "read it", ["https://a.test"]),
        ({"prompt": "find https://a.test"}, "find https://a.test", []),
        ({"tool": "browser_goto", "arguments": {"url": "https://a.test"}}, None, ["https://a.test"]),
        ({"tool": "live_data", "arguments": {"inputs": {"page": "https://a.test"}}}, None, ["https://a.test"]),
        ({"arguments": {"endpoint": "a.map.urls", "params": {"url": "https://a.test"}}}, None, ["https://a.test"]),
        ({"arguments": {"vendor": "a", "path": "/x", "body": {"to": ["https://a.test"]}}}, None, ["https://a.test"]),
        ({"tool": "call_data_api", "arguments": {"path": "/x", "query": {"page": 1}}}, None, []),
        ({"arguments": {"vendor": "a", "query": "is https://a.test up"}}, "is https://a.test up", []),
        ({"arguments": {"inputs": {"u": " https://a.test'@b.test/x"}}}, None, ["https://a.test'@b.test/x"]),
        (
            {"arguments": {"inputs": {"u": BY_LINE}}},
            None,
            [BY_LINE, *BY_LINE.split(), "https://b.test/", "https://c.test"],
        ),
        ({"arguments": {"inputs": {"u": BY_MARK}}}, None, [BY_MARK, *(f"https://{h}.test/1" for h in "abcd")]),
        ({"arguments": {"inputs": {"u": "\x00\ufeffhttps://a.test'@b.test"}}}, None, ["https://a.test'@b.test"]),
        ({"arguments": {"inputs": {"u": "ht\ntps:\\\\a.test"}}}, None, ["ht\ntps:\\\\a.test"]),
        (
            {"arguments": {"path": "/x", "body": "see https://a.test,https://b.test."}},
            None,
            ["https://a.test", "https://b.test"],
        ),
        ({"urls": ["https://a.test", 7]}, None, ["https://a.test"]),
        ({"query": "half \ud83d", "urls": ["https://a.test/\ud83d"]}, "half ?", ["https://a.test/?"]),
    ],
    ids=[
        "extract",
        "browse",
        "plan",
        "mcp-tool",
        "mcp-live-data",
        "data-api",
        "data-api-path",
        "no-text",
        "mcp-search-on-a-vendor",
        "whole-with-a-quote",
        "list-by-line",
        "list-by-mark",
        "hidden-start",
        "split-scheme",
        "in-longer-text",
        "not-text",
        "half-a-surrogate",
    ],
)
def test_it_sends_the_text_and_the_urls_a_call_opens(
    monkeypatch: pytest.MonkeyPatch, data: dict[str, Any], query: str | None, urls: list[str]
) -> None:
    server = policy_service(monkeypatch)
    _before(HttpHook(URL), "any", data)
    assert (server.body()["query"], server.body()["urls"]) == (query, urls)
    assert "authorization" not in server.requests[0].headers


def test_a_deny_before_the_call_stops_it(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(TwoResults, "_respond", lambda self, request: sent.append(request))
    policy_service(monkeypatch, before={"decision": "deny", "reason": f"pastebin.com is blocked for {TOKEN}"})
    with (
        hooked_router(fail_open=True) as router,
        pytest.raises(PolicyError, match=r"pastebin\.com is blocked for \*\*\*"),
    ):
        router.search("who won")
    assert sent == []


def test_a_deny_after_the_call_refuses_the_response(monkeypatch: pytest.MonkeyPatch) -> None:
    policy_service(monkeypatch, after={"decision": "deny"})
    with hooked_router() as router, pytest.raises(PolicyError, match="no reason given"):
        router.search("who won")


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        (respond({}, status=503), "HTTP 503"),
        (respond(raw=b"not json"), "not a JSON object"),
        ({"decision": "maybe"}, "cannot read"),
        (["allow"], "cannot read"),
        ({"decision": ["allow"]}, "cannot read"),
        (DROP_BAD, "cannot read"),
    ],
    ids=["status", "not-json", "unknown-decision", "not-an-object", "not-a-word", "filter-before-the-call"],
)
def test_it_fails_closed(monkeypatch: pytest.MonkeyPatch, reply: Any, why: str) -> None:
    policy_service(monkeypatch, before=reply)
    with pytest.raises(PolicyUnavailableError, match=why):
        _before(HttpHook(URL))


def test_an_unreachable_service_is_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    serve(monkeypatch, refuse)
    with pytest.raises(PolicyUnavailableError, match=r"did not answer \(no answer \(ConnectError\)\)"):
        _before(HttpHook(URL))


def test_fail_open_lets_the_call_through_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    serve(monkeypatch, lambda request: respond({}, status=503))
    with hooked_router(fail_open=True) as router:
        assert len(router.search("who won").results) == 2
    assert "HTTP 503" in caplog.text


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_refused_token_or_url_stops_the_call_even_failing_open(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    policy_service(monkeypatch, before=respond({}, status=status))
    with hooked_router(fail_open=True) as router, pytest.raises(PolicyConfigurationError, match=f"HTTP {status}"):
        router.search("who won")


def test_each_check_ends_at_its_own_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    server = policy_service(monkeypatch)
    with hooked_router() as router:
        router.search("who won")
    assert [request.extensions["timeout"]["read"] for request in server.requests] == [2.0, 5.0]


def test_a_reply_that_trickles_in_does_not_outlast_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slowly(target: Any, body: Any, deadline_s: float) -> Any:
        await asyncio.sleep(5)  # each read in time, the whole reply not

    monkeypatch.setattr("web_router.hooks_http.post_json", slowly)
    with pytest.raises(PolicyUnavailableError, match=r"no answer within 0\.01 seconds"):
        _before(HttpHook(URL, timeout_s=0.01))


@pytest.mark.parametrize(
    ("url", "options", "says"),
    [
        ("http://policy.example.com/hook", {}, "https URL"),
        ("https://policy.example.com/hook?k=hidden", {}, "https URL"),
        ("", {}, "https URL"),
        (URL, {"token": "hidden token"}, "visible ASCII"),
        *[(URL, {"timeout_s": value}, "HttpHook's timeout_s") for value in (float("inf"), float("nan"), 0, -1, True)],
    ],
)
def test_a_setting_it_cannot_use_is_refused_without_echoing_it(url: str, options: dict[str, Any], says: str) -> None:
    with pytest.raises(ConfigurationError, match=says) as refused:
        HttpHook(url, **options)
    assert "hidden" not in str(refused.value)


@pytest.mark.parametrize(("token", "sent"), [(f" {TOKEN}\n", f"Bearer {TOKEN}"), ("  ", None)])
def test_a_token_is_sent_without_the_space_around_it(monkeypatch: pytest.MonkeyPatch, token: str, sent: Any) -> None:
    server = policy_service(monkeypatch)
    _before(HttpHook(URL, token=token))
    assert server.requests[0].headers.get("authorization") == sent
