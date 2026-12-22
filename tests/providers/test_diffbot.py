"""Diffbot search provider tests.

The payload below is trimmed from a live response of 2026-12-11: a search for
``diffbot knowledge graph``. Also seen live: a ``size`` above 400 answers with
400 results.
"""

from __future__ import annotations

import os

import httpx
import pytest

from web_router.exceptions import ProviderError, UnsupportedParameterError
from web_router.providers.diffbot import DiffbotProvider
from web_router.types import SearchRequest

SEARCHED = {
    "query": ["diffbot knowledge graph"],
    "search_results": [
        {
            "score": 0.992,
            "pageUrl": "https://www.diffbot.com/products/knowledge-graph",
            "title": "Knowledge Graph | Diffbot",
            "content": "# Knowledge Graph\n\nAccess a graph database of over 10 billion entities.",
        },
        {
            "score": 0.847,
            "pageUrl": "https://github.com/diffbot",
            "title": "Diffbot",
            "date": "Thu, 12 Mar 2026 00:00:00 GMT",
            "content": "Diffbot has 59 repositories available.",
        },
    ],
    "timeMs": 154,
}

KEY = {"api_key": "test-token"}


def test_the_query_is_sent_as_a_list_and_max_results_as_size() -> None:
    provider = DiffbotProvider(**KEY)
    assert provider._build_payload(SearchRequest(query="q")) == {"text": ["q"]}
    assert provider._build_payload(SearchRequest(query="q", max_results=4)) == {"text": ["q"], "size": 4}


def test_a_search_is_a_post_with_the_token_as_a_bearer() -> None:
    sent: list[httpx.Request] = []
    provider = DiffbotProvider(
        **KEY, transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200, json=SEARCHED))
    )

    response = provider.search(SearchRequest(query="q"))

    assert (sent[0].method, sent[0].url.host, sent[0].url.path) == ("POST", "llm.diffbot.com", "/api/v1/web_search")
    assert sent[0].headers["authorization"] == "Bearer test-token"
    assert len(response.results) == 2


@pytest.mark.parametrize(
    "option",
    [
        {"include_domains": ["a.com"]},
        {"exclude_domains": ["b.com"]},
        {"recency": "week"},
        {"country": "US"},
        {"locale": "en"},
        {"search_depth": "lite"},
        {"effort": "low"},
    ],
)
def test_an_unmapped_search_option_is_refused_rather_than_dropped(option: dict) -> None:
    with pytest.raises(UnsupportedParameterError, match=next(iter(option))):
        DiffbotProvider(**KEY).validate(SearchRequest(query="q", **option))


def test_results_map_and_nothing_is_invented() -> None:
    response = DiffbotProvider(**KEY)._to_response(SearchRequest(query="q"), SEARCHED)
    first, second = response.results

    assert response.provider == "diffbot" and response.raw == SEARCHED
    assert first.url == "https://www.diffbot.com/products/knowledge-graph"
    assert first.title == "Knowledge Graph | Diffbot"
    assert first.description == first.content == SEARCHED["search_results"][0]["content"]
    assert (first.score, first.published_date, first.extra) == (0.992, None, {})
    assert second.published_date == "Thu, 12 Mar 2026 00:00:00 GMT"


@pytest.mark.parametrize("body", [{}, {"code": 500, "message": "error"}, {"search_results": None}])
def test_a_reply_without_a_results_list_is_an_error_not_an_empty_search(body: dict) -> None:
    provider = DiffbotProvider(**KEY, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    with pytest.raises(ProviderError, match="search_results"):
        provider.search(SearchRequest(query="q"))


def test_an_empty_results_list_is_a_search_that_found_nothing() -> None:
    assert DiffbotProvider(**KEY)._to_response(SearchRequest(query="q"), {"search_results": []}).results == []


_LIVE = pytest.mark.skipif(not os.getenv("DIFFBOT_API_TOKEN"), reason="DIFFBOT_API_TOKEN not set")


@pytest.mark.integration
@_LIVE
def test_live_search_returns_results() -> None:
    response = DiffbotProvider().search(SearchRequest(query="python asyncio tutorial", max_results=3))
    assert 0 < len(response.results) <= 3
    assert all(result.url.startswith("http") and result.content for result in response.results)
