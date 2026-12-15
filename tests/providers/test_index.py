"""A search's vertical ``index`` refused: by a backend without it, and beside the options it cannot take."""

from __future__ import annotations

from typing import Any

import pytest

from web_router import (
    InvalidParameterError,
    SearchIndex,
    UnsupportedIndexError,
    UnsupportedParameterError,
    WebRouter,
)
from web_router.types import SearchRequest

pytest.importorskip("nimble_python", reason="nimble extra not installed")
from tests._search_index_fakes import Sent, search_with, sent_fixture  # noqa: F401
from web_router.providers.perplexity import PerplexityProvider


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


def test_a_named_backend_without_the_index_says_so_before_its_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)

    with WebRouter("brave") as router, pytest.raises(UnsupportedIndexError, match="nimble"):
        router.search("ai labs", data_apis=False, index="company")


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


@pytest.mark.parametrize("index", ["news", "code"])
def test_nimble_lite_indexes_refuse_a_time_window(sent: Sent, index: str) -> None:
    with pytest.raises(UnsupportedParameterError, match=f"'{index}' index"):
        search_with("nimble", index=index, recency="day")

    assert sent.calls == []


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


@pytest.mark.parametrize(
    ("provider", "index", "options"),
    [
        ("tavily", "news", {"country": "US"}),
        ("exa", "company", {"startPublishedDate": "2026-01-01"}),
    ],
)
def test_a_vendor_spelling_of_an_option_the_index_cannot_take_is_refused_unsent(
    sent: Sent, provider: str, index: str, options: dict[str, Any]
) -> None:
    with pytest.raises(InvalidParameterError, match="provider_options"):
        search_with(provider, index=index, provider_options=options)

    assert sent.calls == []
