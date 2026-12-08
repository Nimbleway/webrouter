"""Desearch request, response and credential handling through WebRouter."""

from __future__ import annotations

import json
import os
import traceback
from pathlib import Path
from typing import Any

import httpx
import pytest

from web_router import AsyncWebRouter, Provider, WebRouter
from web_router.exceptions import ConfigurationError, ProviderError, UnsupportedParameterError

KEY = "synthetic-desearch-canary"
FIXTURE = Path(__file__).parent / "fixtures" / "desearch_web.json"


@pytest.fixture
def search_page() -> dict[str, Any]:
    """Two results and billing metadata recorded from a Desearch web search."""
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_public_router_maps_one_page_and_preserves_raw(
    monkeypatch: pytest.MonkeyPatch, search_page: dict[str, Any]
) -> None:
    monkeypatch.setenv("DESEARCH_API_KEY", KEY)

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path == "/web"
        assert request.url.host == "api.desearch.ai"
        assert request.headers["authorization"] == KEY
        assert dict(request.url.params) == {"query": "docs & examples", "start": "20"}
        assert request.content == b""
        return httpx.Response(200, json=search_page)

    with WebRouter(
        provider=Provider.DESEARCH,
        provider_config={"desearch": {"transport": httpx.MockTransport(answer)}},
    ) as router:
        result = router.search("docs & examples", max_results=1, provider_options={"start": 20})
    assert result.provider == "desearch" and result.query == "docs & examples"
    assert result.raw == search_page and len(result.results) == 1 < len(search_page["data"])
    hit = search_page["data"][0]
    assert result.results[0].url == hit["link"] and result.results[0].title == hit["title"]
    assert result.results[0].description == hit["snippet"] and result.results[0].content == hit["snippet"]
    assert result.results[0].extra == {k: v for k, v in hit.items() if k not in {"link", "title", "snippet"}}
    assert result.cost_usd == search_page["cost_usd"]


async def test_async_router_maps_empty_snippets_and_keeps_order(search_page: dict[str, Any]) -> None:
    hit = search_page["data"][0]
    body = {"data": [hit, {**hit, "title": "Empty snippet", "snippet": ""}]}

    def answer(request: httpx.Request) -> httpx.Response:
        assert dict(request.url.params) == {"query": "docs"}
        return httpx.Response(200, json=body)

    async with AsyncWebRouter(
        provider="desearch",
        provider_config={"desearch": {"api_key": KEY, "transport": httpx.MockTransport(answer)}},
    ) as router:
        result = await router.search("docs", max_results=100)
    assert [item.title for item in result.results] == [hit["title"], "Empty snippet"]
    assert result.results[1].description == ""


def test_missing_credentials_and_unsupported_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DESEARCH_API_KEY", raising=False)
    with pytest.raises(ConfigurationError), WebRouter(provider="desearch") as router:
        router.search("docs")

    def unexpected_request(_: httpx.Request) -> httpx.Response:
        pytest.fail("Unsupported filters must be rejected before the request.")

    with (
        WebRouter(
            provider="desearch",
            provider_config={"desearch": {"api_key": KEY, "transport": httpx.MockTransport(unexpected_request)}},
        ) as router,
        pytest.raises(UnsupportedParameterError),
    ):
        router.search("docs", country="US")


def _assert_safe(error: ProviderError) -> None:
    assert KEY not in "".join(traceback.format_exception(error))
    assert error.original is None and error.__cause__ is None and error.__context__ is None


@pytest.mark.parametrize("body", [{"data": []}, {"data": KEY}, {"data": [{"snippet": KEY}]}])
def test_empty_and_malformed_pages(body: dict[str, Any]) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=body))
    config = {"desearch": {"api_key": KEY, "transport": transport}}
    with WebRouter(provider="desearch", provider_config=config) as router:
        if body["data"] == []:
            assert router.search("docs").results == []
        else:
            with pytest.raises(ProviderError) as caught:
                router.search("docs")
            _assert_safe(caught.value)


@pytest.mark.parametrize("status", [401, 402, 429, 500])
async def test_http_failure_keeps_retry_metadata_without_reflecting_the_key(status: int) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            json={"error": f"Rejected {request.headers['authorization']}"},
            headers={"Retry-After": "2"},
        )

    async with AsyncWebRouter(
        provider="desearch", provider_config={"desearch": {"api_key": KEY, "transport": httpx.MockTransport(answer)}}
    ) as router:
        with pytest.raises(ProviderError) as caught:
            await router.search("docs")
    _assert_safe(caught.value)
    assert caught.value.status_code == status and caught.value.retry_after == 2
    assert f"HTTP {status}" in str(caught.value)


def test_transport_failure_does_not_reflect_the_key() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"Rejected {request.headers['authorization']}", request=request)

    with (
        WebRouter(
            provider="desearch", provider_config={"desearch": {"api_key": KEY, "transport": httpx.MockTransport(fail)}}
        ) as router,
        pytest.raises(ProviderError) as caught,
    ):
        router.search("docs")
    _assert_safe(caught.value)


@pytest.mark.integration
def test_live_desearch_search() -> None:
    if not os.environ.get("DESEARCH_API_KEY"):
        pytest.skip("DESEARCH_API_KEY not set")
    with WebRouter(provider=Provider.DESEARCH) as router:
        result = router.search("PostgreSQL CREATE INDEX documentation", max_results=3)
    assert len(result.results) == 3
    assert result.raw and len(result.raw["data"]) <= 20
    assert all(hit.url.startswith("https://") and hit.title and hit.content for hit in result.results)
