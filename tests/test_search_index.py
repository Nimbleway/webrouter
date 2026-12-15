"""A search's vertical ``index``: one name, the option of whichever backend serves it."""

from __future__ import annotations

from typing import Any, get_args

import pytest

from web_router import (
    SearchIndex,
)
from web_router.constants_index import INDEX_CALLS
from web_router.types import NORMALIZED_PARAMETERS, SearchRequest, SearchResponse

pytest.importorskip("nimble_python", reason="nimble extra not installed")
from tests._search_index_fakes import BACKENDS, Sent, built, search_with, sent_fixture  # noqa: F401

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


def test_a_nimble_index_served_only_at_lite_takes_lite_or_no_depth(sent: Sent) -> None:
    search_with("nimble", index="news", search_depth="lite")
    search_with("nimble", index="news")
    search_with("nimble", index="company", search_depth="fast")

    assert [payload.get("search_depth") for _, payload in sent.calls] == ["lite", None, "standard"]


def test_the_mcp_tool_names_the_index_that_served() -> None:
    from web_router.mcp.shaping import shape_search

    served = SearchResponse(provider="exa", query="q", index="people")
    assert shape_search(served, "h1", budget=2000)["index"] == "people"
    assert "index" not in shape_search(SearchResponse(provider="exa", query="q"), "h1", budget=2000)


def test_the_cli_passes_the_index_to_the_search() -> None:
    from web_router.cli.commands import _search_call
    from web_router.cli.parser import build_parser

    seen: dict[str, Any] = {}

    class _Router:
        def search(self, query: str, **options: Any) -> None:
            seen.update(options)

    _search_call(_Router(), build_parser().parse_args(["search", "q", "--index", "people"]))  # type: ignore[arg-type]

    assert seen["index"] == "people"


def test_an_unset_depth_on_a_lite_only_index_is_priced_at_lite() -> None:
    from web_router.routing.attempts import Attempt
    from web_router.routing.pricing import attempt_mode

    def mode(provider: str, **options: Any) -> str | None:
        return attempt_mode(Attempt(tool="search", provider=provider, request=SearchRequest(query="q", **options)))

    assert (mode("nimble", index="code"), mode("nimble", index="company"), mode("nimble")) == ("lite", None, None)
