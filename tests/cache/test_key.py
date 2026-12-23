"""The key spec: the shipped test vectors, which params a key holds, and the tool registry."""

from __future__ import annotations

import inspect
import json
from collections.abc import Iterator
from importlib import resources
from typing import Any

import pytest

from web_router import AnswerRequest, ConfigurationError, ExtractRequest, SearchRequest, WebRouter, cache_key
from web_router.cache import (
    UncacheableCallError,
    cache_tools,
    register_cache_tool,
    unregister_cache_tool,
)
from web_router.cache.key import key_document
from web_router.constants_cache import (
    ANSWER_KEYED,
    ANSWER_UNKEYED,
    EXTRACT_KEYED,
    EXTRACT_UNKEYED,
    SEARCH_KEYED,
    SEARCH_UNKEYED,
)

VECTORS = json.loads(resources.files("web_router").joinpath("data/cache_key_vectors.json").read_text("utf-8"))
QUERY = {"query": "nvidia q3 earnings"}
PAGE = {"url": "https://example.com/a", "format": "markdown"}


@pytest.mark.parametrize("vector", VECTORS["vectors"], ids=lambda vector: vector["name"])
def test_every_vector_gives_its_document_and_key(vector: dict[str, Any]) -> None:
    scope = vector.get("scope")
    if vector.get("invalid"):
        with pytest.raises(ValueError):
            cache_key(vector["tool"], vector["params"], scope=scope)
        return
    if "uncacheable" in vector:
        with pytest.raises(UncacheableCallError) as caught:
            cache_key(vector["tool"], vector["params"], scope=scope)
        assert caught.value.reason == vector["uncacheable"]
        return
    assert key_document(vector["tool"], vector["params"], scope=scope) == vector["document"]
    assert cache_key(vector["tool"], vector["params"], scope=scope) == vector["key"]


def test_vectors_marked_alike_share_a_key_and_no_others_do() -> None:
    vectors = {vector["name"]: vector for vector in VECTORS["vectors"]}
    for vector in vectors.values():
        if "same_as" in vector:
            assert vector["key"] == vectors[vector["same_as"]]["key"], vector["name"]
    distinct = [vector["key"] for vector in vectors.values() if "key" in vector and "same_as" not in vector]
    assert len(distinct) == len(set(distinct))


CHANGED_SEARCH = {
    "search_depth": "deep",
    "index": "news",
    "include_domains": ["sec.gov"],
    "exclude_domains": ["reddit.com"],
    "recency": "week",
    "country": "US",
    "locale": "en",
    "safe_search": "strict",
    "mode": "exa-instant",
}


@pytest.mark.parametrize("field", sorted(CHANGED_SEARCH))
def test_every_keyed_search_field_changes_the_key(field: str) -> None:
    assert cache_key("search", {**QUERY, field: CHANGED_SEARCH[field]}) != cache_key("search", QUERY)


@pytest.mark.parametrize("field, value", [("format", "html"), ("mode", "tavily-advanced")])
def test_every_keyed_extract_field_changes_the_key(field: str, value: str) -> None:
    assert cache_key("extract", {**PAGE, field: value}) != cache_key("extract", PAGE)


def test_the_backend_never_changes_a_key() -> None:
    assert cache_key("search", {**QUERY, "provider": "exa"}) == cache_key("search", {**QUERY, "provider": "brave"})
    assert cache_key("extract", {**PAGE, "provider": "jina"}) == cache_key("extract", PAGE)


def _router_params(tool: str) -> Iterator[str]:
    for name, parameter in inspect.signature(getattr(WebRouter, tool)).parameters.items():
        if parameter.kind is parameter.KEYWORD_ONLY:
            yield name


def test_the_search_spec_decides_every_search_param() -> None:
    # A new search option must be keyed or left out on purpose; one the spec forgot would be served stale.
    every = set(SearchRequest.model_fields) | set(_router_params("search"))
    assert every <= SEARCH_KEYED | SEARCH_UNKEYED, every - SEARCH_KEYED - SEARCH_UNKEYED


def test_the_extract_spec_decides_every_extract_param() -> None:
    every = (set(ExtractRequest.model_fields) - {"urls"}) | set(_router_params("extract"))
    assert every <= EXTRACT_KEYED | EXTRACT_UNKEYED, every - EXTRACT_KEYED - EXTRACT_UNKEYED


def test_an_unknown_param_is_named_when_it_makes_a_call_uncacheable() -> None:
    with pytest.raises(UncacheableCallError) as caught:
        cache_key("search", {**QUERY, "freshness": "pd"})

    assert caught.value.reason == "unkeyed_param"
    assert caught.value.param == "freshness"
    assert cache_key("search", {**QUERY, "freshness": None}) == cache_key("search", QUERY)


@pytest.mark.parametrize(
    "tool, params",
    [("search", {}), ("extract", {"url": "https://example.com/"}), ("extract", {})],
)
def test_a_call_missing_what_its_key_needs_is_a_value_error(tool: str, params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        cache_key(tool, params)


def test_a_registered_tool_is_keyed_through_its_own_spec() -> None:
    register_cache_tool("serp.google", lambda params: {"query": params["query"].lower()})
    try:
        assert "serp.google" in cache_tools()
        assert cache_key("serp.google", {"query": "A"}) == cache_key("serp.google", {"query": "a"})
        assert cache_key("serp.google", {"query": "a"}) != cache_key("search", {"query": "a"})
        with pytest.raises(ConfigurationError, match="already registered"):
            register_cache_tool("serp.google", lambda params: {})
        register_cache_tool("serp.google", lambda params: {"q": params["query"]}, replace=True)
    finally:
        unregister_cache_tool("serp.google")

    with pytest.raises(UncacheableCallError) as caught:
        cache_key("serp.google", {"query": "a"})
    assert caught.value.reason == "tool"


@pytest.mark.parametrize("tool", ["search", "extract", "answer"])
def test_the_built_in_specs_cannot_be_replaced(tool: str) -> None:
    with pytest.raises(ConfigurationError):
        register_cache_tool(tool, lambda params: {}, replace=True)
    unregister_cache_tool(tool)
    assert tool in cache_tools()


def test_the_name_of_the_cache_s_own_pointer_entry_is_reserved() -> None:
    # An entry stored under it would be read as a CachePointer, fail, and always be a miss.
    with pytest.raises(ConfigurationError, match="reserved"):
        register_cache_tool("pointer", lambda params: {})
    assert "pointer" not in cache_tools()


@pytest.mark.parametrize("url", ["https://user:secretpw@[::g]/", "https://user:secretpw@example.com:secretpw/"])
def test_a_refused_url_never_shows_in_its_error(url: str) -> None:
    with pytest.raises(ValueError) as caught:
        cache_key("extract", {"url": url, "format": "markdown"})
    assert "secretpw" not in str(caught.value) and "::g" not in str(caught.value)


def test_a_refused_value_never_shows_in_its_error() -> None:
    with pytest.raises(ValueError, match=r"include_domains.*type int") as caught:
        cache_key("search", {**QUERY, "include_domains": ["secret.example", 5]})
    assert "secret" not in str(caught.value)

    not_text: Any = b"secret-team"
    with pytest.raises(ValueError, match="scope") as caught:
        cache_key("search", QUERY, scope=not_text)
    assert "secret" not in str(caught.value)

    register_cache_tool("test.values", lambda params: {"terms": ("secret", "query")})
    try:
        with pytest.raises(ValueError, match="terms") as caught:
            cache_key("test.values", {})
    finally:
        unregister_cache_tool("test.values")
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize(
    "name", ["Serp.Google", "serp..google", "serp google", "", "1serp", "serp-google", "serp.1google"]
)
def test_a_tool_name_is_lowercase_words_dotted_by_service(name: str) -> None:
    with pytest.raises(ConfigurationError, match="lowercase"):
        register_cache_tool(name, lambda params: {})


def test_a_lone_surrogate_is_refused_rather_than_keyed() -> None:
    with pytest.raises(ValueError):
        key_document("search", {"query": "nvidia \ud800"})


@pytest.mark.parametrize(
    "fields", [{"n": 1.5}, {"n": {"nested": 1}}, {"n": [1, 2]}, ["not", "a", "dict"], {1: "a name that is not text"}]
)
def test_a_registered_spec_may_return_only_values_every_language_writes_alike(fields: Any) -> None:
    register_cache_tool("test.values", lambda params: fields)
    try:
        with pytest.raises(ValueError, match="key spec returned"):
            cache_key("test.values", {})
    finally:
        unregister_cache_tool("test.values")


def test_a_registered_spec_may_return_whole_numbers_booleans_and_lists_of_text() -> None:
    register_cache_tool("test.values", lambda params: {"page": 2, "safe": True, "sites": ["a"]})
    try:
        assert key_document("test.values", {}) == (
            '{"params":{"page":2,"safe":true,"sites":["a"]},"scope":null,"tool":"test.values","version":1}'
        )
    finally:
        unregister_cache_tool("test.values")


def test_the_answer_spec_decides_every_answer_param() -> None:
    every = set(AnswerRequest.model_fields) | set(_router_params("answer"))
    assert every <= ANSWER_KEYED | ANSWER_UNKEYED, every - ANSWER_KEYED - ANSWER_UNKEYED


@pytest.mark.parametrize("field", sorted(set(CHANGED_SEARCH) & ANSWER_KEYED))
def test_every_keyed_answer_field_changes_the_key(field: str) -> None:
    assert cache_key("answer", {**QUERY, field: CHANGED_SEARCH[field]}) != cache_key("answer", QUERY)


@pytest.mark.parametrize("scope", ["", 7])
def test_a_scope_is_text_that_is_not_empty(scope: Any) -> None:
    with pytest.raises(ValueError, match="scope"):
        cache_key("search", QUERY, scope=scope)
