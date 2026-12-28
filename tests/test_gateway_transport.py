"""A call to a WebRouter Gateway: what is sent, and what an answer or a failure becomes, with httpx's network faked."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from web_router.client_gateway_transport import AsyncGatewayTransport, GatewayTransport
from web_router.client_requests import build_search_request
from web_router.constants import ENV_BY_PROVIDER
from web_router.constants_user_agent import WEB_ROUTER_USER_AGENT
from web_router.exceptions import ConfigurationError, DeadlineExceededError, ProviderError
from web_router.exceptions_gateway import GatewayError, GatewayVendorError
from web_router.types import SearchResponse

URL, KEY, REQUEST_ID = "https://gateway.example.com/team/", "wr-gateway-key-0123456789", "req-1"
PLANTED = "planted-secret"
ANSWER = {"vendor": "exa", "query": "q", "results": [{"title": "T", "url": "https://example.com"}]}
NAMES_NO_VENDOR = '{"provider": "exa", "query": "q", "results": []}'
Handler = Callable[[httpx.Request], httpx.Response]
Call = Callable[..., SearchResponse]


@pytest.fixture(params=["sync", "async"])
def call(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Call:
    """One search through the transport, ``handler`` standing in for the network."""

    def run(handler: Handler, timeout: float | None = None) -> SearchResponse:
        async def ahandle(_: Any, sent: httpx.Request) -> httpx.Response:
            return handler(sent)

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda _, sent: handler(sent))
        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", ahandle)
        search = build_search_request("q", provider_options=None, max_results=3)
        padded = f" {KEY}\n"  # as a secrets file may hold it; the header must carry it trimmed
        if request.param == "sync":
            return GatewayTransport(URL, padded).call("search", search, SearchResponse, "auto", timeout)
        return asyncio.run(AsyncGatewayTransport(URL, padded).call("search", search, SearchResponse, "auto", timeout))

    return run


def _answering(status: int, body: Any, **headers: str) -> Handler:
    sent = {"X-WebRouter-Request-Id": REQUEST_ID, **headers}
    return lambda _: httpx.Response(status, json=body, headers=sent)


def _refusing(status: int, code: str, details: Any, **headers: str) -> Handler:
    error = {"code": code, "message": "why.", "request_id": REQUEST_ID, "details": details}
    return _answering(status, {"error": error}, **headers)


def test_a_call_sends_the_gateway_key_and_the_callers_options_only(call: Call, monkeypatch: pytest.MonkeyPatch) -> None:
    secrets = [name for name in ENV_BY_PROVIDER.values() if name]
    for name in [*secrets, "CAPSOLVER_API_KEY", "CAPSOLVER_EXTENSION_PATH"]:
        monkeypatch.setenv(name, PLANTED)
    seen: list[httpx.Request] = []

    def handler(sent: httpx.Request) -> httpx.Response:
        seen.append(sent)
        return httpx.Response(200, json=ANSWER)

    assert call(handler).results[0].title == "T"
    (sent,) = seen
    assert (sent.method, str(sent.url)) == ("POST", "https://gateway.example.com/team/v1/search")
    assert sent.headers["Authorization"] == f"Bearer {KEY}"
    assert sent.headers["User-Agent"] == WEB_ROUTER_USER_AGENT
    assert json.loads(sent.content) == {"query": "q", "max_results": 3, "vendor": "auto"}
    assert PLANTED not in f"{sent.url}{sent.headers.raw}{sent.content!r}"


def test_a_field_a_newer_gateway_added_is_left_out_at_any_depth(call: Call) -> None:
    results = [{"title": "T", "url": "https://example.com", "new": {"a": 1}}, {"title": "U", "url": "https://b.com"}]
    decision = {"hops": [{"id": "search:exa", "new": 1}], "new": 2}
    answer = call(_answering(200, {**ANSWER, "results": results, "new": [1], "decision": decision}))
    assert [one.title for one in answer.results] == ["T", "U"]


@pytest.mark.parametrize(
    "body", [json.dumps({**ANSWER, "results": "none", "new": 1}), NAMES_NO_VENDOR, "[1]", "[" * 200_000]
)
def test_an_answer_that_cannot_be_read_says_it_may_have_been_billed(call: Call, body: str) -> None:
    with pytest.raises(GatewayError, match=f"different versions.*may have been billed.*{REQUEST_ID}") as caught:
        call(lambda _: httpx.Response(200, text=body, headers={"X-WebRouter-Request-Id": REQUEST_ID}))
    assert (caught.value.code, caught.value.request_id) == ("unreadable_answer", REQUEST_ID)
    assert caught.value.__context__ is None  # pydantic's error would quote the answer


def test_a_refusal_carries_what_the_gateway_said(call: Call) -> None:
    details = {"retryable": True, "limit": "rpm"}
    with pytest.raises(GatewayError, match=r"\[rate_limited\] why\. \(request req-1\)") as caught:
        call(_refusing(429, "rate_limited", details, **{"Retry-After": "7"}))
    error = caught.value
    assert (error.code, error.status_code, error.request_id) == ("rate_limited", 429, REQUEST_ID)
    assert (error.retryable, error.retry_after, error.details) == (True, 7.0, details)


@pytest.mark.parametrize(
    ("details", "wait"), [({"retryable": "false"}, "Wed, 21 Oct 2026 07:28:00 GMT"), (["no", "mapping"], "9" * 400)]
)
def test_a_refusal_not_marked_retryable_is_not(call: Call, details: Any, wait: str) -> None:
    """Such as one refused after an attempt was sent and billed."""
    with pytest.raises(GatewayError) as caught:
        call(_refusing(503, "gateway_busy", details, **{"Retry-After": wait}))
    assert (caught.value.retryable, caught.value.retry_after) == (False, None)


def test_failed_vendors_are_a_vendor_error_with_the_code_and_request_id(call: Call) -> None:
    with pytest.raises(ProviderError, match=REQUEST_ID) as caught:
        call(_refusing(502, "vendor_error", {}))
    error = caught.value
    assert isinstance(error, GatewayVendorError) and error.request_id == REQUEST_ID
    assert (error.provider, error.code, error.status_code, error.retryable) == ("auto", "vendor_error", 502, False)


@pytest.mark.parametrize(
    ("status", "body", "billed"),
    [(504, "<html>", True), (404, '{"error": {"code": 404, "message": "no"}}', False), (302, "<html>", False)],
)
def test_an_answer_from_something_else_names_its_status(call: Call, status: int, body: str, billed: bool) -> None:
    """A proxy's own page, or another API's error; a redirect is not followed, so the key goes nowhere else."""
    seen: list[httpx.URL] = []

    def handler(sent: httpx.Request) -> httpx.Response:
        seen.append(sent.url)
        return httpx.Response(status, text=body, headers={"Location": "https://elsewhere.example.com/"})

    with pytest.raises(GatewayError, match=f"HTTP {status}") as caught:
        call(handler)
    assert caught.value.status_code == status and len(seen) == 1
    assert ("may have been billed" in str(caught.value)) is billed


@pytest.mark.parametrize(
    ("failure", "code", "retryable", "says"),
    [
        (httpx.ConnectTimeout, "unreachable", True, "nothing was sent"),
        (httpx.RemoteProtocolError, "connection_lost", False, "may have been billed"),
    ],
)
def test_a_lost_connection_says_whether_the_call_was_sent(
    call: Call, failure: type[httpx.TransportError], code: str, retryable: bool, says: str
) -> None:
    sends: list[httpx.Request] = []

    def handler(sent: httpx.Request) -> httpx.Response:
        sends.append(sent)
        raise failure("down", request=sent)

    with pytest.raises(GatewayError, match=says) as caught:
        call(handler)
    assert (caught.value.code, caught.value.retryable, len(sends)) == (code, retryable, 1)
    assert caught.value.__context__ is None, "httpx's error holds the request, and so the key"


def test_a_timeout_reaches_httpx_and_says_the_call_may_still_be_billed(call: Call) -> None:
    limits: list[dict[str, float]] = []

    def handler(sent: httpx.Request) -> httpx.Response:
        limits.append(sent.extensions["timeout"])
        raise httpx.ReadTimeout("late", request=sent)

    with pytest.raises(DeadlineExceededError, match=r"5s deadline.*may still finish the call and bill it"):
        call(handler, timeout=5)
    with pytest.raises(DeadlineExceededError, match="600s deadline"):
        call(handler)
    assert [(one["read"], one["connect"]) for one in limits] == [(5, 5), (600, 10)]


def _no_free_connection(sent: httpx.Request) -> httpx.Response:
    raise httpx.PoolTimeout("full", request=sent)


@pytest.mark.parametrize(("handler", "timeout"), [(lambda _: pytest.fail("sent"), 0), (_no_free_connection, 5)])
def test_a_call_out_of_time_before_it_is_sent_bills_nothing(call: Call, handler: Handler, timeout: float) -> None:
    with pytest.raises(DeadlineExceededError) as caught:
        call(handler, timeout=timeout)
    assert "bill" not in str(caught.value)


@pytest.mark.parametrize(
    ("url", "key", "says"),
    [
        ("", KEY, "needs its url"),
        ("http://gateway.example.com", KEY, "The Gateway's url must use https"),
        ("https://a..b", KEY, "The Gateway's url is not an absolute"),
        (URL, "", "api_key must be a non-empty"),
        (URL, " \n", "api_key must be a non-empty"),
        (URL, f"{PLANTED}\n{PLANTED}", "api_key must be a non-empty"),
    ],
)
def test_a_url_or_key_that_cannot_be_used_is_refused_unechoed(url: str, key: str, says: str) -> None:
    with pytest.raises(ConfigurationError, match=says) as caught:
        GatewayTransport(url, key)
    assert PLANTED not in str(caught.value)
