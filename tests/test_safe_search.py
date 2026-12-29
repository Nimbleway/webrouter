"""``safe_search``: what each backend is sent, when it is refused, and the record of what was sent and confirmed."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tests.conftest import FakeProvider
from web_router import registry, registry_answer
from web_router.exceptions import UnsupportedParameterError
from web_router.providers._safe_search import SAFE_SEARCH, refused_safe_search, safe_search_fields
from web_router.providers.auto import AutoProvider
from web_router.providers.tavily import TavilyProvider
from web_router.types import SearchRequest, SearchResponse
from web_router.types_answer import AnswerRequest


class Unmapped(FakeProvider):
    name = "fake"
    supported_parameters = frozenset({"max_results"})


def _search(provider: FakeProvider, **options: Any) -> SearchResponse:
    return provider.search(SearchRequest(query="q", **options))


def test_every_backend_that_claims_the_option_has_a_row_and_every_row_a_backend() -> None:
    classes = [
        *map(registry.get_provider_class, registry.available_providers()),
        *map(registry_answer.get_answer_provider_class, registry_answer.available_answer_providers()),
    ]
    claiming = {cls.name for cls in classes if "safe_search" in cls.supported_parameters and cls.name != "auto"}
    assert claiming == set(SAFE_SEARCH)
    assert len(claiming) >= 7


@pytest.mark.parametrize("name", ["octen", "specstream", "webiq", "tavily-litellm", "exa-litellm"])
def test_a_backend_not_checked_live_refuses_a_filter_and_sends_no_off(name: str) -> None:
    """Fails closed until a live run shows the backend applies the field."""
    with pytest.raises(UnsupportedParameterError, match="safe_search"):
        registry.get_provider_class(name)(api_key="k").validate(SearchRequest(query="q", safe_search="strict"))
    assert safe_search_fields(name, SearchRequest(query="q", safe_search="off")) == {}


def test_tavily_through_a_proxy_sends_no_filter_field() -> None:
    off = SearchRequest(query="q", safe_search="off")
    assert "safe_search" not in registry.get_provider_class("tavily-litellm")(api_key="k")._vendor_payload(off)


def test_off_is_served_by_every_backend_and_counts_as_unset() -> None:
    request = SearchRequest(query="q", safe_search="off")
    assert "safe_search" not in request.specified_parameters()
    assert _search(Unmapped(), safe_search="off").safe_search.sent is None  # nothing to send it as


@pytest.mark.parametrize("level", ["moderate", "strict"])
def test_a_filtering_level_is_refused_unsent_by_a_backend_with_no_setting(level: str) -> None:
    provider = Unmapped()
    with pytest.raises(UnsupportedParameterError, match="safe_search"):
        _search(provider, safe_search=level)
    assert provider.requests == []


@pytest.mark.parametrize(
    ("name", "level", "sent"),
    [
        ("brave", "moderate", {"safesearch": "moderate"}),
        ("nimble", "off", {"safe_search": "off"}),  # an explicit off is sent
        ("exa", "strict", {"moderation": True}),
        ("exa", "off", {"moderation": False}),
        ("tavily", "off", {"safe_search": False}),
    ],
)
def test_each_level_goes_out_in_the_backends_own_words(name: str, level: str, sent: dict[str, Any]) -> None:
    assert safe_search_fields(name, SearchRequest(query="q", safe_search=level)) == sent


def test_unset_sends_nothing() -> None:
    assert all(safe_search_fields(name, SearchRequest(query="q")) == {} for name in SAFE_SEARCH)


FAST: dict[str, Any] = {"mode": "tavily-fast"}
FAST_BY_OPTION: dict[str, Any] = {"provider_options": {"search_depth": "ultra-fast"}}
OVERRIDDEN: dict[str, Any] = {"mode": "tavily-fast", "provider_options": {"search_depth": "advanced"}}


@pytest.mark.parametrize("depth", [FAST, FAST_BY_OPTION], ids=["mode", "provider-options"])
def test_a_tavily_depth_without_safe_search_refuses_a_filter_and_sends_no_off(depth: dict[str, Any]) -> None:
    """The depth sent decides, whether a mode or ``provider_options`` (applied last) sets it."""
    assert refused_safe_search(TavilyProvider, SearchRequest(query="q", safe_search="strict", **depth)) == {
        "safe_search": "strict"
    }
    off = SearchRequest(query="q", safe_search="off", **depth)
    assert (refused_safe_search(TavilyProvider, off), safe_search_fields("tavily", off)) == ({}, {})


def test_provider_options_overriding_a_fast_mode_send_the_filter() -> None:
    request = SearchRequest(query="q", safe_search="strict", **OVERRIDDEN)
    assert (refused_safe_search(TavilyProvider, request), safe_search_fields("tavily", request)) == (
        {},
        {"safe_search": True},
    )


def _tavily(seen: list[dict[str, Any]]) -> TavilyProvider:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"query": "q", "results": [{"url": "https://a.com", "content": "c"}]})

    return TavilyProvider(api_key="test-key", transport=httpx.MockTransport(handle))


def test_a_pinned_tavily_call_on_a_fast_depth_refuses_a_filter_before_sending_and_leaves_off_out() -> None:
    seen: list[dict[str, Any]] = []
    provider = _tavily(seen)
    with pytest.raises(UnsupportedParameterError, match="safe_search"):
        provider.search(SearchRequest(query="q", safe_search="strict", **FAST_BY_OPTION))
    assert seen == []
    response = provider.search(SearchRequest(query="q", safe_search="off", **FAST_BY_OPTION))
    assert (seen[0]["search_depth"], "safe_search" in seen[0]) == ("ultra-fast", False)
    assert response.safe_search is not None and response.safe_search.sent is None


def test_auto_passes_tavily_over_on_a_fast_depth_for_a_filter_but_not_for_off() -> None:
    auto = AutoProvider(chain=[("tavily", {}), ("brave", {})])
    assert auto._eligible(SearchRequest(query="q", safe_search="strict", **FAST_BY_OPTION)) == [(1, "brave")]
    assert auto._eligible(SearchRequest(query="q", safe_search="off", **FAST_BY_OPTION)) == [
        (0, "tavily"),
        (1, "brave"),
    ]


def test_setting_the_vendor_field_beside_the_option_is_refused() -> None:
    request = SearchRequest(query="q", safe_search="off", provider_options={"safe_search": True})
    assert refused_safe_search(TavilyProvider, request) == {"safe_search": "off"}
    assert refused_safe_search(TavilyProvider, SearchRequest(query="q", provider_options={"safe_search": True})) == {}


def test_an_answer_backend_without_the_setting_refuses_a_filter() -> None:
    from tests.conftest import FakeAnswerProvider

    provider = type("NoFilter", (FakeAnswerProvider,), {"supported_parameters": frozenset()})()
    with pytest.raises(UnsupportedParameterError, match="safe_search"):
        provider.answer(AnswerRequest(query="q", safe_search="strict"))
    assert provider.answer(AnswerRequest(query="q", safe_search="off")).safe_search.requested == "off"


def test_setting_it_twice_is_refused_before_anything_is_sent() -> None:
    provider = type("Exa", (FakeProvider,), {"name": "exa"})()
    with pytest.raises(UnsupportedParameterError, match="safe_search"):
        _search(provider, safe_search="strict", provider_options={"moderation": False})
    assert provider.requests == []


def test_an_answer_backend_refuses_it_set_twice() -> None:
    from tests.conftest import FakeAnswerProvider

    provider = type("Brave", (FakeAnswerProvider,), {"name": "brave"})()
    with pytest.raises(UnsupportedParameterError, match="set it one way"):
        provider.answer(AnswerRequest(query="q", safe_search="strict", provider_options={"safesearch": "off"}))
