"""Firecrawl search provider tests, against replies recorded in ``_firecrawl_recorded``."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlparse

import httpx
import pytest

from tests.providers._firecrawl_recorded import RECORDED, RECORDED_DEEP
from tests.routing_helpers import Table
from web_router import Budget, WebRouter
from web_router.exceptions import ConfigurationError, ProviderError, UnsupportedParameterError
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers.firecrawl import FirecrawlProvider
from web_router.routing.attempts import Attempt
from web_router.routing.pricing import attempt_cost
from web_router.types import SearchRequest


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> FirecrawlProvider:
    monkeypatch.setenv("FIRECRAWL_API_KEY", "test-key")
    return FirecrawlProvider()


def _answered_with(body: dict[str, Any], sent: list[httpx.Request] | None = None, **kwargs: Any) -> FirecrawlProvider:
    def reply(request: httpx.Request) -> httpx.Response:
        if sent is not None:
            sent.append(request)
        return httpx.Response(200, json=body)

    return FirecrawlProvider(transport=httpx.MockTransport(reply), **kwargs)


def test_a_search_sends_the_query_and_limit_alone(provider: FirecrawlProvider) -> None:
    assert provider._build_payload(SearchRequest(query="q", max_results=10)) == {"query": "q", "limit": 10}
    assert provider._build_payload(SearchRequest(query="q")) == {"query": "q"}


def test_max_results_past_firecrawls_ceiling_is_sent_as_the_ceiling(provider: FirecrawlProvider) -> None:
    assert provider._build_payload(SearchRequest(query="q", max_results=500))["limit"] == 100


def test_deep_asks_firecrawl_to_scrape_each_result_and_lite_adds_nothing(provider: FirecrawlProvider) -> None:
    deep = provider._build_payload(SearchRequest(query="q", search_depth="deep"))
    assert deep == {"query": "q", "scrapeOptions": {"formats": ["markdown"]}}
    assert provider._build_payload(SearchRequest(query="q", search_depth="lite")) == {"query": "q"}


def test_provider_options_reach_the_body_last(provider: FirecrawlProvider) -> None:
    request = SearchRequest(query="q", max_results=5, provider_options={"limit": 7, "tbs": "qdr:w"})
    assert provider._build_payload(request) == {"query": "q", "limit": 7, "tbs": "qdr:w"}


def test_the_search_posts_to_v2_with_a_bearer_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FIRECRAWL_API_KEY", "test-key")
    sent: list[httpx.Request] = []
    response = _answered_with(RECORDED, sent).search(SearchRequest(query="q", max_results=3))

    assert sent[0].method == "POST" and sent[0].url.host == "api.firecrawl.dev"
    assert sent[0].url.path == "/v2/search"
    assert sent[0].headers["authorization"] == "Bearer test-key"
    assert len(response.results) == 3 and response.cost_source is None


def test_the_domain_lists_are_sent_as_firecrawls_own_fields(provider: FirecrawlProvider) -> None:
    included = provider._build_payload(SearchRequest(query="q", include_domains=["python.org", "docs.rs"]))
    excluded = provider._build_payload(SearchRequest(query="q", exclude_domains=["medium.com"]))

    assert included == {"query": "q", "includeDomains": ["python.org", "docs.rs"]}
    assert excluded == {"query": "q", "excludeDomains": ["medium.com"]}


@pytest.mark.parametrize(
    "options",
    [
        {"include_domains": ["a.com"], "exclude_domains": ["b.com"]},
        {"include_domains": ["github.com/python"]},
        {"exclude_domains": ["https://example.com"]},
        {"include_domains": ["site:a.com OR b"]},
    ],
    ids=["both-lists", "path", "protocol", "operator"],
)
def test_a_domain_list_firecrawl_cannot_take_is_refused_unsent(options: dict) -> None:
    sent: list[httpx.Request] = []
    provider = _answered_with(RECORDED, sent, allow_keyless=True)
    with pytest.raises(UnsupportedParameterError, match="one domain list, not both"):
        provider.search(SearchRequest(query="q", **options))
    assert not sent


def test_a_query_past_firecrawls_limit_with_its_operators_is_refused_unsent() -> None:
    """Firecrawl adds the lists to the query as site: operators; past 2,048 characters it finds nothing."""
    sent: list[httpx.Request] = []
    provider = _answered_with(RECORDED, sent, allow_keyless=True)
    domains = [f"example{n}.com" for n in range(150)]
    assert len(" ".join(["q", *(f"-site:{domain}" for domain in domains[:100])])) <= 2048
    provider.search(SearchRequest(query="q", exclude_domains=domains[:100]))

    with pytest.raises(InvalidParameterError, match="at most 2048 characters"):
        provider.search(SearchRequest(query="q", include_domains=domains))
    assert len(sent) == 1


def test_firecrawls_query_limit_counts_an_emoji_as_two() -> None:
    """Firecrawl measures the query in UTF-16 code units: 2,048 code points with one emoji came back empty."""
    sent: list[httpx.Request] = []
    provider = _answered_with(RECORDED, sent, allow_keyless=True)
    provider.search(SearchRequest(query="\U0001f600" + "a" * 2046))

    with pytest.raises(InvalidParameterError, match="this one would be 2049"):
        provider.search(SearchRequest(query="\U0001f600" + "a" * 2047))
    assert len(sent) == 1


def _keyed(sent: list[httpx.Request]) -> dict[str, Any]:
    """Settings for a keyed Firecrawl member whose transport records each request it is sent."""

    def reply(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=RECORDED)

    return {"api_key": "fc-test", "transport": httpx.MockTransport(reply)}


def test_a_query_past_firecrawls_limit_is_charged_nothing_by_a_budget(priced: Table) -> None:
    """The search is refused before it is sent, so the estimate the budget charged for it is given back."""
    sent: list[httpx.Request] = []
    priced.update(firecrawl=(0.01, None))
    router = WebRouter(provider="firecrawl", provider_config={"firecrawl": _keyed(sent)})
    with router.budget(Budget(max_cost_usd=0.10)) as shared:
        with pytest.raises(InvalidParameterError, match="at most 2048 characters"):
            shared.search("a" * 2049)
        assert (shared.status().spent_usd, shared.status().reserved_usd) == (0.0, 0.0)
        assert not sent
        shared.search("a" * 2048)  # a search that is sent is counted
        assert shared.status().spent_usd == pytest.approx(0.01)


def test_auto_passes_firecrawl_over_for_a_query_past_its_limit_so_the_next_backend_fits_the_budget(
    priced: Table, fake_provider: Any
) -> None:
    sent: list[httpx.Request] = []
    priced.update(firecrawl=(0.04, None), fake=(0.04, None))
    router = WebRouter(provider_config={"auto": {"chain": {"search": [("firecrawl", _keyed(sent)), "fake"]}}})
    response = router.search("a" * 2049, budget=Budget(max_cost_usd=0.06))
    assert response.provider == "fake" and not sent, "Firecrawl sent nothing, so its estimate leaves room for fake"
    assert [attempt.est_cost_usd for attempt in response.decision.attempts] == [0.0, 0.04]


@pytest.mark.parametrize(
    "option",
    [
        {"recency": "week"},
        {"country": "US"},
        {"locale": "en"},
        {"effort": "low"},
        {"search_depth": "fast"},
    ],
)
def test_an_option_firecrawl_search_does_not_map_is_refused(provider: FirecrawlProvider, option: dict) -> None:
    with pytest.raises(UnsupportedParameterError, match=next(iter(option))):
        provider.validate(SearchRequest(query="q", **option))


def test_results_map_with_the_description_cut_to_a_snippet(provider: FirecrawlProvider) -> None:
    response = provider._to_response(SearchRequest(query="q"), RECORDED)
    first, second, _ = response.results
    long_description = RECORDED["data"]["web"][0]["description"]

    assert response.provider == "firecrawl" and response.raw == RECORDED
    assert response.request_id == "01a20dd6-1586-7147-8390-8b9599a07fc4"
    assert first.url == "https://docs.python.org/3/howto/a-conceptual-overview-of-asyncio.html"
    assert first.title == "A conceptual overview of asyncio"
    assert len(first.description) < len(long_description)
    assert long_description.startswith(first.description.removesuffix("\u2026"))
    assert first.content == long_description
    assert first.extra == {"position": 1} and first.score is None and first.published_date is None
    assert second.description == second.content == RECORDED["data"]["web"][1]["description"]


def test_lite_cuts_the_content_to_a_snippet_too(provider: FirecrawlProvider) -> None:
    first = provider._to_response(SearchRequest(query="q", search_depth="lite"), RECORDED).results[0]
    assert first.content == first.description


def test_deep_content_is_the_scraped_page_and_its_metadata_stays_in_extra(provider: FirecrawlProvider) -> None:
    (result,) = provider._to_response(SearchRequest(query="q", search_depth="deep"), RECORDED_DEEP).results
    hit = RECORDED_DEEP["data"]["web"][0]

    assert result.content == hit["markdown"]
    assert result.description == hit["description"]
    assert result.extra == {"position": 1, "metadata": hit["metadata"]}


@pytest.mark.parametrize("body", [{}, {"success": True, "data": []}])
def test_a_reply_without_a_data_object_is_an_error_not_an_empty_search(
    monkeypatch: pytest.MonkeyPatch, body: dict
) -> None:
    monkeypatch.setenv("FIRECRAWL_API_KEY", "test-key")
    with pytest.raises(ProviderError, match="data object"):
        _answered_with(body).search(SearchRequest(query="q"))


def test_news_asked_for_through_sources_is_kept_in_raw_beside_no_web_results(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FIRECRAWL_API_KEY", "test-key")
    body = {"success": True, "data": {"news": [{"title": "T", "url": "https://example.com/n"}]}}
    request = SearchRequest(query="q", provider_options={"sources": ["news"]})

    response = _answered_with(body).search(request)

    assert response.results == [] and response.raw == body


def test_a_refused_search_raises_with_firecrawls_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FIRECRAWL_API_KEY", "test-key")
    with pytest.raises(ProviderError, match="Insufficient credits"):
        _answered_with({"success": False, "error": "Insufficient credits"}).search(SearchRequest(query="q"))


def test_a_missing_key_raises_unless_the_keyless_tier_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    with pytest.raises(ConfigurationError, match="FIRECRAWL_API_KEY"):
        FirecrawlProvider()

    sent: list[httpx.Request] = []
    response = _answered_with(RECORDED, sent, allow_keyless=True).search(SearchRequest(query="q"))

    assert "authorization" not in sent[0].headers
    assert (response.cost_usd, response.cost_source) == (0.0, "keyless")


@pytest.mark.integration
def test_live_search_returns_results() -> None:
    if not os.environ.get("FIRECRAWL_API_KEY"):
        pytest.skip("FIRECRAWL_API_KEY not set")
    response = FirecrawlProvider().search(SearchRequest(query="python asyncio tutorial", max_results=3))
    assert 0 < len(response.results) <= 3
    assert all(result.url.startswith("http") for result in response.results)


@pytest.mark.integration
@pytest.mark.parametrize("list_name", ["include_domains", "exclude_domains"])
def test_live_domain_lists_keep_to_or_drop_the_domain(list_name: str) -> None:
    if not os.environ.get("FIRECRAWL_API_KEY"):
        pytest.skip("FIRECRAWL_API_KEY not set")
    request = SearchRequest(query="asyncio", max_results=5, **{list_name: ["python.org"]})
    response = FirecrawlProvider().search(request)
    hosts = [urlparse(result.url).hostname or "" for result in response.results]
    on_domain = [host == "python.org" or host.endswith(".python.org") for host in hosts]
    assert response.results
    assert all(on_domain) if list_name == "include_domains" else not any(on_domain)


@pytest.mark.integration
def test_live_deep_search_returns_each_page() -> None:
    if not os.environ.get("FIRECRAWL_API_KEY"):
        pytest.skip("FIRECRAWL_API_KEY not set")
    request = SearchRequest(query="python asyncio tutorial", max_results=2, search_depth="deep")
    response = FirecrawlProvider().search(request)
    assert response.results and all(len(result.content) > len(result.description) for result in response.results)


@pytest.mark.parametrize(("max_results", "estimate"), [(None, 0.01), (10, 0.01), (11, None)])
def test_a_search_for_more_results_than_the_price_assumes_is_unpriced(
    max_results: int | None, estimate: float | None
) -> None:
    request = SearchRequest(query="q", max_results=max_results)
    cost = attempt_cost(Attempt(tool="search", provider="firecrawl", request=request))
    assert cost == (pytest.approx(estimate) if estimate is not None else None)
