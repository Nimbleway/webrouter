"""A search's vertical ``index``: one name, the option of whichever backend serves it, and ``auto``'s fallback."""

from __future__ import annotations

from typing import Any, get_args

import pytest

from web_router import (
    InvalidParameterError,
    SearchIndex,
    UnsupportedIndexError,
    UnsupportedParameterError,
    WebRouter,
)
from web_router.constants import MCP_SEARCH_PROPERTIES
from web_router.constants_index import INDEX_CALLS
from web_router.types import NORMALIZED_PARAMETERS, SearchRequest, SearchResponse

pytest.importorskip("nimble_python", reason="nimble extra not installed")
pytest.importorskip("tavily", reason="tavily extra not installed")
from tests._search_index_fakes import BACKENDS, Sent, built, search_with, sent_fixture  # noqa: F401
from web_router.providers.perplexity import PerplexityProvider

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


def test_the_table_is_the_mapping_and_nothing_else() -> None:
    listed = [
        (index, provider, dict(call.options)) for index, row in INDEX_CALLS.items() for provider, call in row.items()
    ]
    assert listed == _MAPPING
    assert set(INDEX_CALLS) == set(get_args(SearchIndex))


@pytest.mark.parametrize(("index", "provider", "option"), _MAPPING)
def test_a_named_provider_is_asked_for_the_index_in_its_own_words(
    sent: Sent, index: SearchIndex, provider: str, option: dict[str, str]
) -> None:
    response = search_with(provider, index=index)

    assert sent.calls == [(provider, built(provider) | option)]
    assert (response.provider, response.index) == (provider, index)


@pytest.mark.parametrize("provider", sorted(BACKENDS))
def test_a_search_without_an_index_is_sent_as_it_always_was(sent: Sent, provider: str) -> None:
    response = search_with(provider, max_results=3)

    (payload,) = [payload for _, payload in sent.calls]
    assert not {"focus", "category", "topic", "search_type", "index"} & payload.keys()
    assert response.index is None
    assert "index" not in SearchRequest(query="q").specified_parameters()


def test_index_is_a_shared_option_only_the_backends_with_one_map() -> None:
    from web_router.registry import available_providers, get_provider_class

    assert "index" in NORMALIZED_PARAMETERS
    mapping = {name for name in available_providers() if "index" in get_provider_class(name).supported_parameters}
    assert mapping == {"auto", *BACKENDS}


def test_a_named_provider_without_that_index_is_refused_naming_those_that_have_it(sent: Sent) -> None:
    with pytest.raises(UnsupportedIndexError) as raised:
        search_with("nimble", index="people")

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
        search_with("brave", index="news")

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
    sent: Sent, provider: str, index: SearchIndex, option: str, value: Any
) -> None:
    with pytest.raises(UnsupportedParameterError) as raised:
        search_with(provider, index=index, **{option: value})

    assert raised.value.values == {option: value}
    assert f"Its {index!r} index" in str(raised.value)
    assert not isinstance(raised.value, UnsupportedIndexError)
    assert sent.calls == []


def test_a_nimble_index_served_only_at_lite_takes_lite_or_no_depth(sent: Sent) -> None:
    search_with("nimble", index="news", search_depth="lite")
    search_with("nimble", index="news")
    search_with("nimble", index="company", search_depth="fast")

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
    sent: Sent, provider: str, index: SearchIndex, key: str
) -> None:
    with pytest.raises(InvalidParameterError, match=f"as its own {key}") as raised:
        search_with(provider, index=index, provider_options={key: "general"})

    assert raised.value.field == "index"
    assert sent.calls == []


def test_nimbles_company_index_refuses_an_answer_beside_it(sent: Sent) -> None:
    with pytest.raises(InvalidParameterError, match="include_answer"):
        search_with("nimble", index="company", provider_options={"include_answer": True})

    search_with("nimble", index="news", provider_options={"include_answer": True})
    assert sent.names == ["nimble"]


def test_a_pinned_mode_that_writes_the_index_option_is_refused(sent: Sent) -> None:
    provider = PerplexityProvider()

    with pytest.raises(InvalidParameterError, match="search_type"):
        provider.search(SearchRequest(query="q", index="people", mode="perplexity-fast"))

    assert sent.calls == []


def test_the_mcp_tool_and_the_cli_offer_every_index() -> None:
    from web_router.cli.parser import build_parser
    from web_router.mcp.shaping import shape_search

    served = SearchResponse(provider="exa", query="q", index="people")
    assert shape_search(served, "h1", budget=2000)["index"] == "people"
    assert "index" not in shape_search(SearchResponse(provider="exa", query="q"), "h1", budget=2000)

    assert MCP_SEARCH_PROPERTIES["index"]["enum"] == [
        "company",
        "people",
        "news",
        "academic",
        "finance",
        "code",
        "places",
        "shopping",
        "social",
    ]
    assert build_parser().parse_args(["search", "q", "--index", "people"]).index == "people"


@pytest.mark.parametrize("index", ["news", "academic", "code", "places", "shopping", "social"])
def test_nimble_lite_indexes_refuse_a_time_window(sent: Sent, index: str) -> None:
    with pytest.raises(UnsupportedParameterError, match=f"'{index}' index"):
        search_with("nimble", index=index, recency="day")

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


@pytest.mark.parametrize(
    ("provider", "index", "options"),
    [
        ("tavily", "news", {"country": "US"}),
        ("tavily", "finance", {"country": "US"}),
        ("exa", "company", {"startPublishedDate": "2026-01-01"}),
        ("exa", "people", {"excludeDomains": ["spam.com"]}),
        ("nimble", "code", {"time_range": "week"}),
        ("nimble", "company", {"start_date": "2026-01-01"}),
    ],
)
def test_a_vendor_spelling_of_an_option_the_index_cannot_take_is_refused_unsent(
    sent: Sent, provider: str, index: str, options: dict[str, Any]
) -> None:
    with pytest.raises(InvalidParameterError, match="provider_options"):
        search_with(provider, index=index, provider_options=options)

    assert sent.calls == []


def test_an_unset_depth_on_a_lite_only_index_is_priced_at_lite() -> None:
    from web_router.routing.attempts import Attempt
    from web_router.routing.pricing import attempt_mode

    def mode(provider: str, **options: Any) -> str | None:
        return attempt_mode(Attempt(tool="search", provider=provider, request=SearchRequest(query="q", **options)))

    assert (mode("nimble", index="code"), mode("nimble", index="company"), mode("nimble")) == ("lite", None, None)


def test_a_named_backend_without_the_index_says_so_before_its_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)

    with WebRouter("brave") as router, pytest.raises(UnsupportedIndexError, match="nimble"):
        router.search("ai labs", data_apis=False, index="company")
