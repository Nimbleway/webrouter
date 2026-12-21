"""The key spec: the shipped test vectors, which parameters a key holds, and the method registry."""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Iterator
from importlib import resources
from typing import Any

import pytest

from web_router import ConfigurationError, ExtractRequest, SearchRequest, WebRouter, cache_key
from web_router.cache import (
    UncacheableCallError,
    cache_methods,
    register_cache_method,
    unregister_cache_method,
)
from web_router.cache.key import key_document
from web_router.constants_cache import EXTRACT_KEYED, EXTRACT_UNKEYED, SEARCH_KEYED, SEARCH_UNKEYED

VECTORS = json.loads(resources.files("web_router").joinpath("data/cache_key_vectors.json").read_text("utf-8"))
QUERY = {"query": "nvidia q3 earnings"}
PAGE = {"url": "https://example.com/a", "format": "markdown"}


@pytest.mark.parametrize("vector", VECTORS["vectors"], ids=lambda vector: vector["name"])
def test_every_vector_gives_its_document_and_key(vector: dict[str, Any]) -> None:
    if vector.get("invalid"):
        with pytest.raises(ValueError):
            cache_key(vector["method"], vector["params"])
        return
    if "uncacheable" in vector:
        with pytest.raises(UncacheableCallError) as caught:
            cache_key(vector["method"], vector["params"])
        assert caught.value.reason == vector["uncacheable"]
        return
    assert key_document(vector["method"], vector["params"]) == vector["document"]
    assert cache_key(vector["method"], vector["params"]) == vector["key"]


def test_vectors_marked_alike_share_a_key_and_no_others_do() -> None:
    vectors = {vector["name"]: vector for vector in VECTORS["vectors"]}
    for vector in vectors.values():
        if "same_as" in vector:
            assert vector["key"] == vectors[vector["same_as"]]["key"], vector["name"]
    distinct = [vector["key"] for vector in vectors.values() if "key" in vector and "same_as" not in vector]
    assert len(distinct) == len(set(distinct))


def test_a_key_is_hex_and_never_holds_the_query_or_the_url() -> None:
    for method, params in (("search", QUERY), ("extract", PAGE)):
        key = cache_key(method, params)
        assert re.fullmatch(r"[0-9a-f]{64}", key)
        assert "nvidia" not in key and "example" not in key


CHANGED_SEARCH = {
    "search_depth": "deep",
    "index": "news",
    "include_domains": ["sec.gov"],
    "exclude_domains": ["reddit.com"],
    "recency": "week",
    "country": "US",
    "locale": "en",
    "safe_search": "strict",
    "effort": "high",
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


def _router_parameters(method: str) -> Iterator[str]:
    for name, parameter in inspect.signature(getattr(WebRouter, method)).parameters.items():
        if parameter.kind is parameter.KEYWORD_ONLY:
            yield name


def test_the_search_spec_decides_every_search_parameter() -> None:
    # A new search option must be keyed or left out on purpose; one the spec forgot would be served stale.
    every = set(SearchRequest.model_fields) | set(_router_parameters("search"))
    assert every <= SEARCH_KEYED | SEARCH_UNKEYED, every - SEARCH_KEYED - SEARCH_UNKEYED


def test_the_extract_spec_decides_every_extract_parameter() -> None:
    every = (set(ExtractRequest.model_fields) - {"urls"}) | set(_router_parameters("extract"))
    assert every <= EXTRACT_KEYED | EXTRACT_UNKEYED, every - EXTRACT_KEYED - EXTRACT_UNKEYED


def test_an_unknown_parameter_is_named_when_it_makes_a_call_uncacheable() -> None:
    with pytest.raises(UncacheableCallError) as caught:
        cache_key("search", {**QUERY, "freshness": "pd"})

    assert caught.value.reason == "unkeyed_parameter"
    assert caught.value.parameter == "freshness"
    assert cache_key("search", {**QUERY, "freshness": None}) == cache_key("search", QUERY)


@pytest.mark.parametrize(
    "method, params",
    [("search", {"query": "  "}), ("search", {}), ("extract", {"url": "https://example.com/"}), ("extract", {})],
)
def test_a_call_missing_what_its_key_needs_is_a_value_error(method: str, params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        cache_key(method, params)


def test_a_registered_method_is_keyed_through_its_own_spec() -> None:
    register_cache_method("serp.google", lambda params: {"query": params["query"].lower()})
    try:
        assert "serp.google" in cache_methods()
        assert cache_key("serp.google", {"query": "A"}) == cache_key("serp.google", {"query": "a"})
        assert cache_key("serp.google", {"query": "a"}) != cache_key("search", {"query": "a"})
        with pytest.raises(ConfigurationError, match="already registered"):
            register_cache_method("serp.google", lambda params: {})
        register_cache_method("serp.google", lambda params: {"q": params["query"]}, replace=True)
    finally:
        unregister_cache_method("serp.google")

    with pytest.raises(UncacheableCallError) as caught:
        cache_key("serp.google", {"query": "a"})
    assert caught.value.reason == "method"


@pytest.mark.parametrize("method", ["search", "extract"])
def test_the_built_in_specs_cannot_be_replaced(method: str) -> None:
    with pytest.raises(ConfigurationError):
        register_cache_method(method, lambda params: {}, replace=True)
    unregister_cache_method(method)
    assert method in cache_methods()


@pytest.mark.parametrize("name", ["Serp.Google", "serp..google", "serp google", "", "1serp"])
def test_a_method_name_is_lowercase_words_dotted_by_service(name: str) -> None:
    with pytest.raises(ConfigurationError, match="lowercase"):
        register_cache_method(name, lambda params: {})


def test_a_lone_surrogate_is_refused_rather_than_keyed() -> None:
    with pytest.raises(ValueError):
        key_document("search", {"query": "nvidia \ud800"})


@pytest.mark.parametrize(
    "fields", [{"n": 1.5}, {"n": {"nested": 1}}, {"n": [1, 2]}, ["not", "a", "dict"], {1: "a name that is not text"}]
)
def test_a_registered_spec_may_return_only_values_every_language_writes_alike(fields: Any) -> None:
    register_cache_method("test.values", lambda params: fields)
    try:
        with pytest.raises(ValueError, match="key spec returned"):
            cache_key("test.values", {})
    finally:
        unregister_cache_method("test.values")
