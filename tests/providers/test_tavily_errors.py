"""Each error status Tavily answers with is read as the kind it stands for, on search and extract, sync and async."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from web_router.exceptions import ProviderError
from web_router.providers.tavily import TavilyExtractProvider, TavilyProvider
from web_router.types import ExtractRequest, SearchRequest

URL = "https://example.com"
CASES = [
    (401, {"detail": {"error": "Unauthorized: missing or invalid API key."}}, "auth"),
    (429, {"detail": {"error": "Too many requests"}}, "rate_limit"),
    (432, {"detail": {"error": "This request exceeds your plan's set usage limit."}}, "rate_limit"),
    (433, {"detail": {"error": "Pay-As-You-Go Limit exceeded."}}, "rate_limit"),
    (403, {"detail": {"error": "This request exceeds your plan's set usage limit."}}, "rate_limit"),
    (403, {"detail": {"error": "Forbidden"}}, "auth"),
    (432, "not json", "auth"),
    (400, {"detail": {"error": "Query is invalid."}}, "bad_request"),
    (502, {"detail": {"error": "Bad gateway"}}, "upstream"),
]


def _answering(status: int, body: Any) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body) if isinstance(body, dict) else httpx.Response(status, text=body)

    return httpx.MockTransport(handle)


@pytest.mark.parametrize(("status", "body", "kind"), CASES)
def test_a_search_error_status_gets_its_kind(status: int, body: Any, kind: str) -> None:
    provider = TavilyProvider(api_key="test-key", transport=_answering(status, body))
    with pytest.raises(ProviderError) as sync_raised:
        provider.search(SearchRequest(query="hi"))
    with pytest.raises(ProviderError) as async_raised:
        asyncio.run(provider.asearch(SearchRequest(query="hi")))
    for raised in (sync_raised, async_raised):
        assert (raised.value.kind, raised.value.status_code) == (kind, status)
        assert raised.value.retryable is (kind in ("rate_limit", "upstream"))


# The extract path reads errors through the same code as search, so one case covers its wrapper.
def test_an_extract_error_status_gets_its_kind() -> None:
    provider = TavilyExtractProvider(api_key="test-key", transport=_answering(403, {"detail": {"error": "Forbidden"}}))
    with pytest.raises(ProviderError) as sync_raised:
        provider.extract(ExtractRequest(urls=[URL]))
    with pytest.raises(ProviderError) as async_raised:
        asyncio.run(provider.aextract(ExtractRequest(urls=[URL])))
    assert sync_raised.value.kind == async_raised.value.kind == "auth"


KEYLESS_LIMIT = {"error": {"code": "rate_limited", "message": "Keyless limit reached.", "retry_after_seconds": 30}}


def test_a_keyless_limit_is_a_rate_limit_with_its_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    provider = TavilyProvider(allow_keyless=True, transport=_answering(429, KEYLESS_LIMIT))
    with pytest.raises(ProviderError, match="Keyless limit reached") as raised:
        provider.search(SearchRequest(query="hi"))
    assert (raised.value.kind, raised.value.retry_after, raised.value.status_code) == ("rate_limit", 30.0, 429)


@pytest.mark.parametrize(("wait", "expected"), [(None, 12.0), (30, 30.0), (-5, 12.0)])
def test_a_keyless_limit_keeps_its_response_and_its_bodys_wait_wins_over_retry_after(
    monkeypatch: pytest.MonkeyPatch, wait: int | None, expected: float
) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    body = {"error": {"code": "rate_limited", "message": "Keyless limit reached.", "retry_after_seconds": wait}}

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json=body, headers={"Retry-After": "12"})

    provider = TavilyProvider(allow_keyless=True, transport=httpx.MockTransport(handle))
    with pytest.raises(ProviderError) as raised:
        provider.search(SearchRequest(query="hi"))
    assert isinstance(raised.value.__cause__, httpx.HTTPStatusError)
    assert raised.value.original is raised.value.__cause__
    assert (raised.value.kind, raised.value.retry_after) == ("rate_limit", expected)


def test_the_keyless_refusal_is_read_only_on_a_keyless_call() -> None:
    """A keyed call answered with that body is read by its status, as Tavily's SDK read it."""
    provider = TavilyProvider(api_key="test-key", transport=_answering(401, KEYLESS_LIMIT))
    with pytest.raises(ProviderError) as raised:
        provider.search(SearchRequest(query="hi"))
    assert (raised.value.kind, raised.value.retry_after) == ("auth", None)


def test_a_timeout_is_a_timeout() -> None:
    def hang(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out", request=request)

    with pytest.raises(ProviderError) as raised:
        TavilyProvider(api_key="test-key", transport=httpx.MockTransport(hang)).search(SearchRequest(query="hi"))
    assert raised.value.kind == "timeout"
