"""Check Nimble search payload keys against the API schema."""

from __future__ import annotations

from typing import get_args

import pytest

from web_router.providers.nimble import NimbleProvider
from web_router.types import SearchDepth, SearchRequest

# Request body fields for /v2/search in Nimble's OpenAPI spec.
NIMBLE_SEARCH_FIELDS = frozenset(
    {
        "content_type",
        "country",
        "deep_search",
        "end_date",
        "exclude_domains",
        "focus",
        "full_content",
        "include_answer",
        "include_domains",
        "locale",
        "max_results",
        "max_subagents",
        "output_format",
        "query",
        "search_depth",
        "start_date",
        "time_range",
    }
)


SAMPLE_VALUES: dict[str, object] = {
    "max_results": 5,
    "search_depth": "deep",
    "include_domains": ["a.com"],
    "exclude_domains": ["b.com"],
    "country": "US",
    "locale": "en",
    "recency": "week",
    "effort": "low",
}


def test_every_mapped_nimble_key_is_a_field_its_search_declares(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NIMBLE_API_KEY", "test-key")
    provider = NimbleProvider(api_key="test-key")
    supported = {key: value for key, value in SAMPLE_VALUES.items() if key in provider.supported_parameters}
    try:
        sent = {
            key
            for depth in get_args(SearchDepth)
            for key in provider._build_payload(SearchRequest(query="hi", **{**supported, "search_depth": depth}))
        }
    finally:
        provider.close()

    assert sent <= NIMBLE_SEARCH_FIELDS, (
        f"nimble sends {sorted(sent - NIMBLE_SEARCH_FIELDS)}, which it does not declare"
    )
