"""Fields sent to Tavily's search endpoint."""

from __future__ import annotations

import json
from typing import get_args

import httpx
import pytest

from web_router.providers.tavily import TavilyProvider
from web_router.types import SearchDepth, SearchRequest

# Tavily search fields (docs.tavily.com, checked 2026-12-09). The transport consumes timeout.
DOCUMENTED_SEARCH_FIELDS = {
    "query",
    "search_depth",
    "topic",
    "time_range",
    "start_date",
    "end_date",
    "days",
    "max_age_hours",
    "max_results",
    "include_domains",
    "exclude_domains",
    "include_domains_mode",
    "include_answer",
    "include_raw_content",
    "include_images",
    "country",
    "auto_parameters",
    "include_favicon",
    "include_usage",
    "exact_match",
    "fetch_timeout",
    "cache_fallback",
    "language",
    "filter_by_language",
    "filter_by_published_date",
    "chunks_per_source",
}


@pytest.mark.parametrize("depth", get_args(SearchDepth))
def test_search_fields_are_documented(depth: SearchDepth) -> None:
    request = SearchRequest(
        query="Python HTTP client documentation",
        search_depth=depth,
        max_results=5,
        include_domains=["python.org"],
        exclude_domains=["example.com"],
        country="US",
        locale="en",
        recency="week",
    )

    def check_fields(outgoing: httpx.Request) -> httpx.Response:
        undocumented = json.loads(outgoing.content).keys() - DOCUMENTED_SEARCH_FIELDS
        assert not undocumented, f"Tavily search sends undocumented fields: {sorted(undocumented)}"
        return httpx.Response(200, json={"results": []})

    provider = TavilyProvider(api_key="test-key", timeout=5, transport=httpx.MockTransport(check_fields))
    try:
        provider.search(request)
    finally:
        provider.close()
