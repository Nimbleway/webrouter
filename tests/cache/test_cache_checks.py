"""The checks every hit passes: ``safe_search`` by default, a service's own, and no other caller's identity."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._routers import Q
from web_router import SearchResponse, SearchResult, WebRouter
from web_router.cache import Cache, MemoryCacheStore
from web_router.cache.checks import DEFAULT_CHECKS
from web_router.types_options import SafeSearchRecord

SEARCH = {"query": Q}


@pytest.fixture
def router(fake_provider: Any) -> Any:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        yield router


def _response(vendor: str, **fields: Any) -> SearchResponse:
    return SearchResponse(provider=vendor, query=Q, results=[SearchResult(url="https://example.com")], **fields)


@pytest.mark.parametrize(("confirmed", "status"), [("strict", "hit"), ("off", "miss")])
def test_an_entry_whose_vendor_echoed_a_weaker_safe_search_is_not_served(confirmed: str, status: str) -> None:
    cache = Cache(MemoryCacheStore())
    strict = {**SEARCH, "safe_search": "strict"}
    record = SafeSearchRecord(requested="strict", vendor_level="strict", sent="strict", confirmed=confirmed)
    cache.store(cache.lookup("search", strict), _response("nimble", safe_search=record), "nimble")

    assert cache.lookup("search", strict).info.status == status


def test_a_hit_runs_the_checks() -> None:
    cache = Cache(MemoryCacheStore(), checks=(lambda entry, params: False,))
    cache.store(cache.lookup("search", SEARCH), _response("brave"), "brave")

    looked = cache.lookup("search", SEARCH)

    assert (looked.info.status, looked.info.reason) == ("miss", "governance")


def test_a_stored_response_that_fails_governance_is_not_served(router: WebRouter) -> None:
    router.search(Q, safe_search="strict")
    store = router._cache.cache_store  # type: ignore[union-attr]
    [key] = list(store._slots)
    entry = store.get_many([key])[0]
    weaker = SafeSearchRecord(requested="moderate", vendor_level=None, sent=None, confirmed=None)
    store.set(key, entry.model_copy(update={"payload": entry.payload.model_copy(update={"safe_search": weaker})}), 60)

    response = router.search(Q, safe_search="strict")

    assert response.cache is not None and (response.cache.status, response.cache.reason) == ("miss", "governance")
    assert len(router.get_provider("fake").requests) == 2


def test_a_check_of_your_own_runs_on_every_hit(fake_provider: Any, fake_extract_provider: Any) -> None:
    refused: list[str] = []

    def no_example_pages(entry: Any, params: Any) -> bool:
        refused.append(entry.tool)
        return False

    cache = Cache(MemoryCacheStore(), checks=(*DEFAULT_CHECKS, no_example_pages))
    with WebRouter("fake", cache=cache) as router:
        router.search(Q)
        search = router.search(Q)
        router.extract("https://example.com/a")
        page = router.extract("https://example.com/a").documents[0]

    assert (search.cache.status, search.cache.reason) == ("miss", "governance")  # type: ignore[union-attr]
    assert (page.cache.status, page.cache.reason) == ("miss", "governance")  # type: ignore[union-attr]
    assert refused == ["search", "extract"]


def test_a_check_that_raises_fails_closed(router: WebRouter) -> None:
    def broken(entry: Any, params: Any) -> bool:
        raise KeyError("x")

    router._cache = Cache(router._cache.cache_store, checks=(broken,))  # type: ignore[union-attr]
    router.search(Q)

    assert router.search(Q).cache.status == "miss"  # type: ignore[union-attr]


def test_a_hit_drops_another_callers_identity_even_when_the_store_kept_it(router: WebRouter) -> None:
    # Another service writing to the same store may keep what a built-in router would strip before storing.
    router.search(Q)
    store = router._cache.cache_store  # type: ignore[union-attr]
    [key] = list(store._slots)
    entry = store.get_many([key])[0]
    matches = router.search("datadog metrics api").data_apis
    theirs = {"request_id": "theirs", "raw": {"theirs": True}, "query": "theirs", "data_apis": matches}
    payload = entry.payload.model_copy(update=theirs)
    store.set(key, entry.model_copy(update={"payload": payload}), 60)

    hit = router.search(Q, data_apis=False)

    assert hit.cache is not None and hit.cache.status == "hit"
    assert matches and (hit.request_id, hit.raw, hit.query, hit.data_apis) == (None, None, Q, [])


def test_the_warning_names_the_check_that_raised_and_never_the_call(caplog: pytest.LogCaptureFixture) -> None:
    class Policy:
        def __repr__(self) -> str:
            return "Policy(secret query)"

        def __call__(self, entry: Any, params: Any) -> bool:
            raise ValueError("secret query")

    def since_launch(entry: Any, params: Any) -> bool:
        raise ValueError("secret query")

    for check in (since_launch, Policy()):
        cache = Cache(MemoryCacheStore(), checks=(check,))
        cache.store(cache.lookup("search", {"query": "secret query"}), _response("fake"), "fake")
        assert not cache.lookup("search", {"query": "secret query"}).hit

    assert "since_launch" in caplog.text and "Policy" in caplog.text and "ValueError" in caplog.text
    assert "secret query" not in caplog.text
