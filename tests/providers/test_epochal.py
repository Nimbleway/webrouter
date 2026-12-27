"""Epochal provider tests.

Mapped from Epochal's Live Search reference (docs.epochal.com/docs/search). Epochal
refuses requests from outside the United States, so the mapping is
documentation-derived and the live test has not run. ``DOCUMENTED`` follows the
documented response fields; ``REFUSED_OUTSIDE_US`` is a recorded answer.
"""

from __future__ import annotations

import os
from datetime import date
from typing import Any

import httpx
import pytest

from web_router.exceptions import ProviderError, UnsupportedParameterError
from web_router.providers._clock import pinned_today
from web_router.providers.epochal import EpochalProvider
from web_router.types import SearchRequest
from web_router.types_errors import CHAIN_STOPPING_KINDS

DOCUMENTED = {
    "request_id": "5f0c1c9e-3f0e-4f6e-9a53-0d8f6b0f2b11",
    "results": [
        {
            "title": "A page with its text",
            "url": "https://example.com/rates",
            "snippet": "The matching passage.",
            "text": "The whole page.",
            "published_at": "2026-12-01T08:00:00Z",
            "domain": "example.com",
            "language": "en",
            "entity": None,
        },
        {
            "title": "An undated page",
            "url": "https://example.org/undated",
            "snippet": "Another passage.",
            "published_at": None,
            "domain": "example.org",
            "language": None,
            "entity": None,
        },
    ],
}

REFUSED_OUTSIDE_US = {
    "error": {
        "type": "url_not_allowed",
        "message": "Epochal is only available in the United States for now. Requests from outside the United States "
        "are refused. We are expanding as soon as we can.",
    }
}


@pytest.fixture
def provider() -> EpochalProvider:
    return EpochalProvider(api_key="test-key")


def _answering(status: int, body: dict[str, Any], sent: list[httpx.Request] | None = None) -> EpochalProvider:
    def answer(request: httpx.Request) -> httpx.Response:
        if sent is not None:
            sent.append(request)
        return httpx.Response(status, json=body)

    return EpochalProvider(api_key="test-key", transport=httpx.MockTransport(answer))


def test_every_mapped_option_reaches_its_field(provider: EpochalProvider) -> None:
    request = SearchRequest(
        query="rate decision",
        max_results=5,
        include_domains=["example.com"],
        exclude_domains=["example.net"],
        country="US",
        locale="en_GB",
        recency="week",
        search_depth="deep",
    )
    with pinned_today(date(2026, 12, 27)):
        payload = provider._build_payload(request)
    assert payload == {
        "query": "rate decision",
        "num_results": 5,
        "domains": ["example.com"],
        "exclude_domains": ["example.net"],
        "location": "US",
        "languages": ["en-GB"],
        "published_after": "2026-12-20T00:00:00Z",
        "include_text": True,
    }


def test_a_bare_search_sends_only_the_query(provider: EpochalProvider) -> None:
    """Epochal answers a 400 for a field it does not know, so nothing extra may ride along."""
    assert provider._build_payload(SearchRequest(query="q")) == {"query": "q"}


def test_max_results_is_held_to_the_most_epochal_accepts(provider: EpochalProvider) -> None:
    assert provider._build_payload(SearchRequest(query="q", max_results=50))["num_results"] == 20


def test_a_search_is_sent_with_its_key_and_read_back() -> None:
    sent: list[httpx.Request] = []

    response = _answering(200, DOCUMENTED, sent).search(SearchRequest(query="q"))

    assert (sent[0].method, str(sent[0].url)) == ("POST", "https://api.epochal.com/v1/search")
    assert sent[0].headers["x-api-key"] == "test-key"
    assert response.request_id == DOCUMENTED["request_id"]
    with_text, undated = response.results
    assert (with_text.description, with_text.content) == ("The matching passage.", "The whole page.")
    assert with_text.published_date == "2026-12-01T08:00:00Z"
    assert with_text.extra["domain"] == "example.com"
    assert (undated.content, undated.published_date, undated.score) == ("Another passage.", None, None)


def test_an_unmapped_option_is_refused_rather_than_dropped(provider: EpochalProvider) -> None:
    with pytest.raises(UnsupportedParameterError):
        provider.validate(SearchRequest(query="q", index="news"))


def test_domain_lists_epochal_would_reject_are_refused_before_sending(provider: EpochalProvider) -> None:
    """It takes both lists at once, but 200 domains between them, and no domain in both."""
    sites = [f"site{n}.example" for n in range(201)]
    provider.validate(SearchRequest(query="q", include_domains=sites[:100], exclude_domains=sites[100:200]))
    with pytest.raises(UnsupportedParameterError):
        provider.validate(SearchRequest(query="q", include_domains=sites[:100], exclude_domains=sites[100:]))
    with pytest.raises(UnsupportedParameterError):
        provider.validate(SearchRequest(query="q", include_domains=["a.example"], exclude_domains=["a.example"]))


def test_a_reply_without_results_is_epochals_failure_so_auto_moves_on() -> None:
    with pytest.raises(ProviderError, match="without a results list") as failed:
        _answering(200, {"request_id": "r", "hits": []}).search(SearchRequest(query="q"))
    assert failed.value.kind not in CHAIN_STOPPING_KINDS


def test_a_refusal_outside_the_us_says_so_and_does_not_blame_the_key() -> None:
    with pytest.raises(ProviderError, match="only available in the United States") as refused:
        _answering(403, REFUSED_OUTSIDE_US).search(SearchRequest(query="q"))
    assert refused.value.kind == "bad_request"


def test_a_403_that_is_not_the_region_block_is_a_refused_key() -> None:
    with pytest.raises(ProviderError) as refused:
        _answering(403, {"error": {"type": "forbidden", "message": "No."}}).search(SearchRequest(query="q"))
    assert refused.value.kind == "auth"


@pytest.mark.integration
def test_live_search_returns_results() -> None:
    if not os.environ.get("EPOCHAL_API_KEY"):
        pytest.skip("EPOCHAL_API_KEY not set")
    response = EpochalProvider().search(SearchRequest(query="python asyncio tutorial", max_results=3))
    assert 0 < len(response.results) <= 3
    assert all(result.url.startswith("http") for result in response.results)
