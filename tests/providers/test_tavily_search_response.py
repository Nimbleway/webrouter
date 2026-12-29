"""Exercise irregular Tavily search replies through the named public router."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from web_router import WebRouter
from web_router.exceptions import ProviderError
from web_router.types import SearchResponse

URL = "https://example.com"


@pytest.mark.parametrize(
    ("payload", "expected_urls"),
    [
        pytest.param({"results": ["broken row", {"url": URL, "content": "snippet"}]}, [URL], id="mixed-results"),
        pytest.param({"results": [{"url": None, "title": "Untargeted"}]}, [""], id="null-url"),
        pytest.param({"results": 7}, [], id="non-list-results"),
        pytest.param({"answer": "42"}, [], id="missing-results"),
        pytest.param([{"url": URL}], [], id="array-envelope"),
    ],
)
def test_named_search_handles_irregular_json(payload: Any, expected_urls: list[str]) -> None:
    requests: list[httpx.Request] = []

    def send(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=payload)

    config = {"tavily": {"api_key": "test-key", "transport": httpx.MockTransport(send)}}
    with WebRouter("tavily", provider_config=config, use_environment=False) as router:
        response = router.search("hi", data_apis=False)

    assert isinstance(response, SearchResponse)
    assert response.provider == "tavily"
    assert [result.url for result in response.results] == expected_urls
    assert response.raw == (payload if isinstance(payload, dict) else None)
    assert len(requests) == 1
    assert requests[0].headers["Authorization"] == "Bearer test-key"


def test_named_search_rejects_a_success_body_that_is_not_json() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="not JSON"))
    config = {"tavily": {"allow_keyless": True, "transport": transport}}
    with (
        WebRouter("tavily", provider_config=config, use_environment=False) as router,
        pytest.raises(ProviderError, match="search failed"),
    ):
        router.search("hi", data_apis=False)
