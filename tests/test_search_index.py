"""A search's vertical ``index``: one name, the option of whichever backend serves it, and ``auto``'s fallback."""

from __future__ import annotations

from typing import Any, get_args

import pytest

from web_router import (
    AsyncWebRouter,
    InvalidParameterError,
    ProviderError,
    SearchIndex,
    UnsupportedIndexError,
    UnsupportedParameterError,
    WebRouter,
)
from web_router.constants import MCP_SEARCH_PROPERTIES
from web_router.constants_index import INDEX_CALLS
from web_router.types import NORMALIZED_PARAMETERS, SearchRequest, SearchResponse, SearchResult

pytest.importorskip("nimble_python", reason="nimble extra not installed")
pytest.importorskip("tavily", reason="tavily extra not installed")

from web_router.providers.exa import ExaProvider
from web_router.providers.nimble import NimbleProvider
from web_router.providers.perplexity import PerplexityProvider
from web_router.providers.tavily import TavilyProvider

_BACKENDS: dict[str, type] = {
    "nimble": NimbleProvider,
    "exa": ExaProvider,
    "tavily": TavilyProvider,
    "perplexity": PerplexityProvider,
}
_KEYS = ("NIMBLE_API_KEY", "EXA_API_KEY", "TAVILY_API_KEY", "PERPLEXITY_API_KEY")

_MAPPING = [
    ("company", "nimble", {"focus": "company"}),
    ("company", "exa", {"category": "company"}),
    ("people", "exa", {"category": "people"}),
    ("people", "perplexity", {"search_type": "people"}),
    ("news", "nimble", {"focus": "news"}),
    ("news", "exa", {"category": "news"}),
    ("news", "tavily", {"topic": "news"}),
    ("academic", "nimble", {"focus": "academic"}),
    ("academic", "exa", {"category": "publication"}),
    ("finance", "tavily", {"topic": "finance"}),
    ("code", "nimble", {"focus": "coding"}),
    ("places", "nimble", {"focus": "location"}),
    ("shopping", "nimble", {"focus": "shopping"}),
    ("social", "nimble", {"focus": "social"}),
]


class _Sent:
    """What each backend was sent, in call order, and which of them fail."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.failing: set[str] = set()
        self.failing_kind: str | None = None

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def answer(self, provider: Any, request: SearchRequest) -> SearchResponse:
        self.calls.append((provider.name, provider._build_payload(request)))
        if provider.name in self.failing:
            raise ProviderError(provider.name, "down", kind=self.failing_kind)
        return SearchResponse(provider=provider.name, query=request.query, results=[SearchResult(url="https://a.com")])


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> _Sent:
    """The four backends with an index, keyed and answering from memory: nothing reaches the network."""
    sent = _Sent()

    def _search(self: Any, request: SearchRequest) -> SearchResponse:
        return sent.answer(self, request)

    async def _asearch(self: Any, request: SearchRequest) -> SearchResponse:
        return sent.answer(self, request)

    for env_var in _KEYS:
        monkeypatch.setenv(env_var, "test-key")
    for cls in _BACKENDS.values():
        monkeypatch.setattr(cls, "_search", _search)
        monkeypatch.setattr(cls, "_asearch", _asearch)
    return sent


def _search(provider: str | None = None, chain: list[str] | None = None, **options: Any) -> SearchResponse:
    config = {"auto": {"chain": chain or ["perplexity", "exa", "tavily", "nimble"]}}
    with WebRouter(provider or "auto", provider_config=config) as router:
        return router.search("ai labs", data_apis=False, **options)


def _built(provider: str, **options: Any) -> dict[str, Any]:
    return _BACKENDS[provider]()._build_payload(SearchRequest(query="ai labs", **options))  # type: ignore[no-any-return]


def test_the_table_is_the_mapping_and_nothing_else() -> None:
    listed = [
        (index, provider, dict(call.options)) for index, row in INDEX_CALLS.items() for provider, call in row.items()
    ]
    assert listed == _MAPPING
    assert set(INDEX_CALLS) == set(get_args(SearchIndex))


@pytest.mark.parametrize(("index", "provider", "option"), _MAPPING)
def test_a_named_provider_is_asked_for_the_index_in_its_own_words(
    sent: _Sent, index: SearchIndex, provider: str, option: dict[str, str]
) -> None:
    response = _search(provider, index=index)

    assert sent.calls == [(provider, _built(provider) | option)]
    assert (response.provider, response.index) == (provider, index)


@pytest.mark.parametrize("provider", sorted(_BACKENDS))
def test_a_search_without_an_index_is_sent_as_it_always_was(sent: _Sent, provider: str) -> None:
    response = _search(provider, max_results=3)

    (payload,) = [payload for _, payload in sent.calls]
    assert not {"focus", "category", "topic", "search_type", "index"} & payload.keys()
    assert response.index is None
    assert "index" not in SearchRequest(query="q").specified_parameters()


def test_index_is_a_shared_option_only_the_backends_with_one_map() -> None:
    from web_router.registry import available_providers, get_provider_class

    assert "index" in NORMALIZED_PARAMETERS
    mapping = {name for name in available_providers() if "index" in get_provider_class(name).supported_parameters}
    assert mapping == {"auto", *_BACKENDS}


def test_a_named_provider_without_that_index_is_refused_naming_those_that_have_it(sent: _Sent) -> None:
    with pytest.raises(UnsupportedIndexError) as raised:
        _search("nimble", index="people")

    assert (raised.value.provider, raised.value.index, raised.value.providers) == (
        "nimble",
        "people",
        ["exa", "perplexity"],
    )
    assert "Backends with a 'people' index: 'exa', 'perplexity'" in str(raised.value)
    assert isinstance(raised.value, UnsupportedParameterError)
    assert sent.calls == []


def test_a_named_provider_with_no_index_at_all_is_refused_the_same_way(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "test-key")

    with pytest.raises(UnsupportedIndexError) as raised:
        _search("brave", index="news")

    assert raised.value.providers == ["nimble", "exa", "tavily"]


@pytest.mark.parametrize(
    ("provider", "index", "option", "value"),
    [
        ("exa", "people", "exclude_domains", ["spam.com"]),
        ("exa", "people", "recency", "week"),
        ("exa", "company", "recency", "week"),
        ("nimble", "company", "recency", "week"),
        ("tavily", "news", "country", "US"),
        ("tavily", "finance", "country", "US"),
        ("perplexity", "people", "effort", "low"),
        ("nimble", "news", "search_depth", "fast"),
        ("nimble", "code", "search_depth", "deep"),
    ],
)
def test_a_named_provider_refuses_an_option_its_index_cannot_take(
    sent: _Sent, provider: str, index: SearchIndex, option: str, value: Any
) -> None:
    with pytest.raises(UnsupportedParameterError) as raised:
        _search(provider, index=index, **{option: value})

    assert raised.value.values == {option: value}
    assert f"Its {index!r} index" in str(raised.value)
    assert not isinstance(raised.value, UnsupportedIndexError)
    assert sent.calls == []


def test_a_nimble_index_served_only_at_lite_takes_lite_or_no_depth(sent: _Sent) -> None:
    _search("nimble", index="news", search_depth="lite")
    _search("nimble", index="news")
    _search("nimble", index="company", search_depth="fast")

    assert [payload.get("search_depth") for _, payload in sent.calls] == ["lite", None, "standard"]


@pytest.mark.parametrize(
    ("provider", "index", "key"),
    [
        ("nimble", "news", "focus"),
        ("exa", "people", "category"),
        ("tavily", "news", "topic"),
        ("perplexity", "people", "search_type"),
    ],
)
def test_an_index_and_the_provider_option_that_selects_one_are_refused_together(
    sent: _Sent, provider: str, index: SearchIndex, key: str
) -> None:
    with pytest.raises(InvalidParameterError, match=f"as its own {key}") as raised:
        _search(provider, index=index, provider_options={key: "general"})

    assert raised.value.field == "index"
    assert sent.calls == []


def test_nimbles_company_index_refuses_an_answer_beside_it(sent: _Sent) -> None:
    with pytest.raises(InvalidParameterError, match="include_answer"):
        _search("nimble", index="company", provider_options={"include_answer": True})

    _search("nimble", index="news", provider_options={"include_answer": True})
    assert sent.names == ["nimble"]


def test_a_pinned_mode_that_writes_the_index_option_is_refused(sent: _Sent) -> None:
    provider = PerplexityProvider()

    with pytest.raises(InvalidParameterError, match="search_type"):
        provider.search(SearchRequest(query="q", index="people", mode="perplexity-fast"))

    assert sent.calls == []


def test_auto_serves_an_index_from_the_first_member_that_has_it(sent: _Sent) -> None:
    response = _search(index="company")

    assert sent.calls == [("exa", _built("exa") | {"category": "company"})]
    assert (response.provider, response.index) == ("exa", "company")


def test_auto_moves_to_the_next_index_member_when_one_fails(sent: _Sent) -> None:
    sent.failing = {"exa"}

    response = _search(index="news")

    assert sent.names == ["exa", "tavily"]
    assert (response.provider, response.index) == ("tavily", "news")


def test_auto_passes_over_a_member_whose_index_refuses_an_option_asked_for(sent: _Sent) -> None:
    response = _search(index="people", exclude_domains=["spam.com"])

    assert sent.names == ["perplexity"]
    assert (response.provider, response.index) == ("perplexity", "people")


def test_auto_searches_the_general_web_when_every_index_member_fails(sent: _Sent) -> None:
    sent.failing = {"exa"}

    response = _search(chain=["exa", "nimble"], index="people")

    assert sent.calls == [
        ("exa", _built("exa") | {"category": "people"}),
        ("exa", _built("exa")),
        ("nimble", _built("nimble")),
    ]
    assert (response.provider, response.index) == ("nimble", None)


def test_auto_searches_the_general_web_when_no_member_has_the_index(sent: _Sent) -> None:
    response = _search(chain=["nimble", "tavily"], index="people", max_results=3)

    assert sent.calls == [("nimble", _built("nimble", max_results=3))]
    assert (response.provider, response.index) == ("nimble", None)


def test_auto_without_an_index_still_raises_when_every_member_fails(sent: _Sent) -> None:
    sent.failing = {"exa", "nimble"}

    with pytest.raises(ProviderError):
        _search(chain=["exa", "nimble"])

    assert sent.names == ["exa", "nimble"]


async def test_the_async_router_does_the_same(sent: _Sent) -> None:
    sent.failing = {"exa"}
    config = {"auto": {"chain": ["exa", "nimble"]}}

    async with AsyncWebRouter("auto", provider_config=config) as router:
        served = await router.search("ai labs", data_apis=False, index="academic")
        fallen_back = await router.search("ai labs", data_apis=False, index="people")
    async with AsyncWebRouter("perplexity") as router:
        named = await router.search("ai labs", data_apis=False, index="people")

    assert (served.provider, served.index) == ("nimble", "academic")
    assert (fallen_back.provider, fallen_back.index) == ("nimble", None)
    assert (named.provider, named.index) == ("perplexity", "people")


def test_the_mcp_tool_and_the_cli_offer_every_index() -> None:
    from web_router.cli.parser import build_parser
    from web_router.mcp.shaping import shape_search

    served = SearchResponse(provider="exa", query="q", index="people")
    assert shape_search(served, "h1", budget=2000)["index"] == "people"
    assert "index" not in shape_search(SearchResponse(provider="exa", query="q"), "h1", budget=2000)

    assert MCP_SEARCH_PROPERTIES["index"]["enum"] == list(get_args(SearchIndex))
    assert build_parser().parse_args(["search", "q", "--index", "people"]).index == "people"


def test_auto_stops_on_a_failure_that_ends_the_chain_without_a_second_walk(sent: _Sent) -> None:
    from web_router.types_errors import CHAIN_STOPPING_KINDS

    sent.failing = {"exa"}
    sent.failing_kind = sorted(CHAIN_STOPPING_KINDS)[0]

    with pytest.raises(ProviderError):
        _search(chain=["exa", "nimble"], index="people")

    assert sent.names == ["exa"]


def test_auto_returns_an_empty_index_answer_without_searching_the_general_web(
    sent: _Sent, monkeypatch: pytest.MonkeyPatch
) -> None:
    def empty(self: Any, request: SearchRequest) -> SearchResponse:
        sent.calls.append((self.name, self._build_payload(request)))
        return SearchResponse(provider=self.name, query=request.query)

    monkeypatch.setattr(ExaProvider, "_search", empty)

    response = _search(chain=["exa", "tavily"], index="company")

    assert sent.names == ["exa"]
    assert (response.provider, response.index, response.results) == ("exa", "company", [])


@pytest.mark.parametrize("index", ["news", "academic", "code", "places", "shopping", "social"])
def test_nimble_lite_indexes_refuse_a_time_window(sent: _Sent, index: str) -> None:
    with pytest.raises(UnsupportedParameterError, match=f"'{index}' index"):
        _search("nimble", index=index, recency="day")

    assert sent.calls == []


def test_the_cli_passes_the_index_to_the_search() -> None:
    from web_router.cli.commands import _search_call
    from web_router.cli.parser import build_parser

    seen: dict[str, Any] = {}

    class _Router:
        def search(self, query: str, **options: Any) -> None:
            seen.update(options)

    _search_call(_Router(), build_parser().parse_args(["search", "q", "--index", "people"]))  # type: ignore[arg-type]

    assert seen["index"] == "people"
