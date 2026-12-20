"""``safe_search``: what each backend is sent, when it is refused, and the record of what was sent and confirmed."""

from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import FakeProvider
from web_router import registry, registry_answer
from web_router.exceptions import ProviderError, UnsupportedParameterError
from web_router.providers._safe_search import SAFE_SEARCH, refused_safe_search, safe_search_fields
from web_router.providers.tavily import TavilyProvider
from web_router.types import SearchRequest, SearchResponse
from web_router.types_answer import AnswerRequest


class Nimble(FakeProvider):
    """A backend named like one that echoes the level it applied, answering with ``echo``."""

    name = "nimble"
    echo: Any = None

    def _respond(self, request: SearchRequest) -> SearchResponse:
        response = super()._respond(request)
        return response.model_copy(update={"raw": {"safe_search": self.echo} if self.echo is not None else {}})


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
    assert len(claiming) >= 12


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
        ("webiq", "moderate", {"safeSearch": "strict"}),  # two levels map up, never down
        ("webiq", "off", {"safeSearch": "off"}),  # an explicit off is sent
        ("exa", "strict", {"moderation": True}),
        ("exa", "off", {"moderation": False}),
        ("tavily", "off", {"safe_search": False}),
    ],
)
def test_each_level_goes_out_in_the_backends_own_words(name: str, level: str, sent: dict[str, Any]) -> None:
    assert safe_search_fields(name, SearchRequest(query="q", safe_search=level)) == sent


def test_unset_sends_nothing() -> None:
    assert all(safe_search_fields(name, SearchRequest(query="q")) == {} for name in SAFE_SEARCH)


def test_a_mode_without_safe_search_refuses_a_filter_and_sends_no_off() -> None:
    on_tier = SearchRequest(query="q", mode="tavily-fast", safe_search="strict")
    assert refused_safe_search(TavilyProvider, on_tier) == {"safe_search": "strict"}
    off_on_tier = SearchRequest(query="q", mode="tavily-fast", safe_search="off")
    assert refused_safe_search(TavilyProvider, off_on_tier) == {}
    assert safe_search_fields("tavily", off_on_tier) == {}


def test_setting_the_vendor_field_beside_the_option_is_refused() -> None:
    request = SearchRequest(query="q", safe_search="off", provider_options={"safe_search": True})
    assert refused_safe_search(TavilyProvider, request) == {"safe_search": "off"}
    assert refused_safe_search(TavilyProvider, SearchRequest(query="q", provider_options={"safe_search": True})) == {}


def test_the_record_names_what_was_asked_sent_and_confirmed() -> None:
    provider = Nimble()
    provider.echo = "strict"
    record = _search(provider, safe_search="strict").safe_search
    assert record is not None
    assert record.model_dump() == {
        "requested": "strict",
        "vendor_level": "strict",
        "sent": "strict",
        "confirmed": "strict",
    }
    assert _search(Nimble()).safe_search is None


@pytest.mark.parametrize(
    ("level", "echo"), [("strict", "moderate"), ("strict", "off"), ("moderate", "off"), ("strict", "x")]
)
def test_an_echo_weaker_than_what_was_sent_withholds_the_answer(level: str, echo: str) -> None:
    provider = Nimble()
    provider.echo = echo
    with pytest.raises(ProviderError, match="weaker") as raised:
        _search(provider, safe_search=level)
    assert raised.value.kind == "upstream"  # the backend answered: the call stays billed


@pytest.mark.parametrize(("level", "echo"), [("moderate", "strict"), ("off", "off"), ("off", "x")])
def test_an_echo_as_strong_or_stronger_passes(level: str, echo: str) -> None:
    provider = Nimble()
    provider.echo = echo
    assert _search(provider, safe_search=level).safe_search.confirmed == echo


def test_a_backend_that_echoes_nothing_confirms_nothing() -> None:
    assert _search(Nimble(), safe_search="strict").safe_search.confirmed is None


def test_an_answer_backend_without_the_setting_refuses_a_filter() -> None:
    from tests.conftest import FakeAnswerProvider

    provider = type("NoFilter", (FakeAnswerProvider,), {"supported_parameters": frozenset()})()
    with pytest.raises(UnsupportedParameterError, match="safe_search"):
        provider.answer(AnswerRequest(query="q", safe_search="strict"))
    assert provider.answer(AnswerRequest(query="q", safe_search="off")).safe_search.requested == "off"


def test_a_chain_keeps_its_members_record() -> None:
    """The response a member answered already carries the member's record: the chain adds none of its own."""
    provider = Nimble()
    provider.echo = "off"  # weaker, but this response is not the chain's own
    member = provider._respond(SearchRequest(query="q")).model_copy(update={"provider": "member"})
    provider._respond = lambda request: member  # type: ignore[method-assign]
    assert _search(provider, safe_search="strict").safe_search is None


def test_setting_it_twice_is_refused_before_anything_is_sent() -> None:
    provider = type("Exa", (FakeProvider,), {"name": "exa"})()
    with pytest.raises(UnsupportedParameterError, match="safe_search"):
        _search(provider, safe_search="strict", provider_options={"moderation": False})
    assert provider.requests == []


def test_an_answer_backend_refuses_it_set_twice() -> None:
    from tests.conftest import FakeAnswerProvider

    provider = type("Brave", (FakeAnswerProvider,), {"name": "brave"})()
    with pytest.raises(UnsupportedParameterError, match="safe_search"):
        provider.answer(AnswerRequest(query="q", safe_search="strict", provider_options={"safesearch": "off"}))
