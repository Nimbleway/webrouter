"""Firecrawl search's domain lists and its query limit: what is sent, what is refused unsent, what a budget counts."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.providers._firecrawl_recorded import RECORDED
from tests.providers.test_firecrawl_search import _answered_with
from tests.routing_helpers import Table
from web_router import Budget, WebRouter
from web_router.exceptions import UnsupportedParameterError
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers.firecrawl import FirecrawlProvider
from web_router.types import SearchRequest


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> FirecrawlProvider:
    monkeypatch.setenv("FIRECRAWL_API_KEY", "test-key")
    return FirecrawlProvider()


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
        {"include_domains": ["site:a.com OR b"]},
    ],
    ids=["both-lists", "path", "operator"],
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
