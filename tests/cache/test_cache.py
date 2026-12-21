"""``Cache`` on its own, as a service without a router uses it: freshness, per-vendor entries and get_or_fetch."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._stores import Clock
from web_router import SearchResponse, SearchResult
from web_router.cache import AsyncMemoryCacheStore, Cache, MemoryCacheStore, SearchCacheEntry

Q = {"query": "nvidia q3 earnings"}


def _response(vendor: str, results: int = 1) -> SearchResponse:
    found = [SearchResult(url=f"https://example.com/{n}") for n in range(results)]
    return SearchResponse(provider=vendor, query=Q["query"], results=found)


def _cache(**kwargs: Any) -> tuple[Cache, Clock]:
    clock = Clock()
    return Cache(MemoryCacheStore(clock=clock), clock=clock, **kwargs), clock


def test_get_or_fetch_fetches_once_and_returns_the_typed_entry() -> None:
    cache, _ = _cache()
    calls: list[int] = []

    def fetch() -> SearchResponse:
        calls.append(1)
        return _response("brave")

    first = cache.get_or_fetch("search", Q, fetch)
    second = cache.get_or_fetch("search", Q, fetch)

    assert len(calls) == 1
    assert (first.info.status, second.info.status) == ("miss", "hit")
    assert type(second.entry) is SearchCacheEntry and second.entry.vendor == "brave"
    assert second.payload.results == first.payload.results


async def test_aget_or_fetch_on_an_async_store() -> None:
    cache = Cache(AsyncMemoryCacheStore())

    async def fetch() -> SearchResponse:
        return _response("brave")

    await cache.aget_or_fetch("search", Q, fetch)
    second = await cache.aget_or_fetch("search", Q, fetch)

    assert second.info.status == "hit"


def test_freshness_is_the_smallest_of_the_calls_the_rule_and_the_ceiling() -> None:
    cache, clock = _cache(max_age=lambda tool, params: 100.0 if params.get("index") == "news" else 1_000.0)
    news = {**Q, "index": "news"}
    cache.store(cache.lookup("search", news), _response("brave"), "brave")
    cache.store(cache.lookup("search", Q), _response("brave"), "brave")
    clock.now += 150

    assert cache.lookup("search", news).info.status == "miss"
    assert cache.lookup("search", Q).info.status == "hit"
    assert cache.lookup("search", Q, max_age=120).info.status == "miss"


def test_entries_are_written_with_the_ceiling_as_their_ttl() -> None:
    cache, clock = _cache(ceiling_s=500)
    cache.store(cache.lookup("search", Q), _response("brave"), "brave")
    clock.now += 501

    assert cache.cache_store.get_many([cache.lookup("search", Q).key]) == [None]


def test_a_stored_list_serves_a_shorter_one_and_an_exhausted_one_serves_any_count() -> None:
    cache, _ = _cache()
    cache.store(cache.lookup("search", Q, requested=10), _response("brave", results=10), "brave")
    cache.store(cache.lookup("search", {**Q, "country": "US"}, requested=10), _response("brave", results=4), "brave")

    assert cache.lookup("search", Q, requested=3).hit
    assert not cache.lookup("search", Q, requested=20).hit
    assert not cache.lookup("search", Q).hit  # the vendor's own default count may differ
    exhausted = {**Q, "country": "US"}  # the vendor had only 4: that is every result there is
    assert all(cache.lookup("search", exhausted, requested=wanted).hit for wanted in (3, 10, 50, None))


def test_a_pinned_call_never_gets_another_vendors_response() -> None:
    cache, _ = _cache(per_vendor=True)
    cache.store(cache.lookup("search", Q), _response("brave"), "brave")

    assert not cache.lookup("search", Q, vendor="exa").hit
    assert cache.lookup("search", Q, vendor="brave").hit


def test_a_pinned_miss_does_not_replace_what_auto_reads_and_auto_gets_the_newest() -> None:
    cache, clock = _cache(per_vendor=True)
    cache.store(cache.lookup("search", Q), _response("brave"), "brave")
    clock.now += 10
    cache.store(cache.lookup("search", Q, vendor="exa"), _response("exa"), "exa")

    auto = cache.lookup("search", Q)
    brave = cache.lookup("search", Q, vendor="brave")

    assert auto.entry is not None and auto.entry.vendor == "exa"
    assert brave.entry is not None and brave.entry.vendor == "brave"


def test_without_per_vendor_entries_a_pinned_call_takes_any_vendors_response() -> None:
    cache, _ = _cache()
    cache.store(cache.lookup("search", Q), _response("brave"), "brave")

    assert cache.lookup("search", Q, vendor="exa").hit


def test_an_entry_records_its_scope_and_its_writer() -> None:
    cache, _ = _cache(scope="team-7", written_by="search-api")
    cache.store(cache.lookup("search", Q), _response("brave"), "brave")

    entry = cache.lookup("search", Q).entry

    assert entry is not None and (entry.scope, entry.written_by) == ("team-7", "search-api")


def test_an_uncacheable_call_is_a_bypass_and_stores_nothing() -> None:
    cache, _ = _cache()
    looked = cache.lookup("search", {**Q, "provider_options": {"x": 1}})

    assert (looked.info.status, looked.info.reason) == ("bypass", "provider_options")
    assert cache.store(looked, _response("brave"), "brave").status == "bypass"
    assert cache.cache_store.size_bytes == 0


def test_an_entry_over_the_stores_limit_reports_too_large() -> None:
    cache = Cache(MemoryCacheStore(max_entry_bytes=100))

    info = cache.store(cache.lookup("search", Q), _response("brave", results=50), "brave")

    assert (info.status, info.reason) == ("bypass", "too_large")


@pytest.mark.parametrize("max_age", [-1, float("nan"), True])
def test_a_max_age_that_is_not_a_number_of_seconds_is_refused(max_age: Any) -> None:
    cache, _ = _cache()

    with pytest.raises(ValueError, match="max_age"):
        cache.lookup("search", Q, max_age=max_age)


def test_a_cache_rule_that_fails_is_a_bypass_not_an_error() -> None:
    def rule(tool: str, params: Any) -> float:
        raise KeyError("index")

    cache, _ = _cache(max_age=rule)

    looked = cache.lookup("search", Q)

    assert (looked.info.status, looked.info.reason) == ("bypass", "max_age_rule")


@pytest.mark.parametrize("max_age", [-5, float("inf"), "1h"])
def test_a_cache_refuses_a_default_max_age_that_is_not_seconds(max_age: Any) -> None:
    with pytest.raises(ValueError, match="max_age"):
        Cache(MemoryCacheStore(), max_age=max_age)


def test_a_pointer_older_than_the_call_allows_is_not_followed() -> None:
    cache, clock = _cache(per_vendor=True)
    cache.store(cache.lookup("search", Q), _response("brave"), "brave")
    clock.now += 100

    assert not cache.lookup("search", Q, max_age=50).hit
    assert cache.lookup("search", Q, max_age=150).hit


def test_an_entry_of_another_tool_under_the_same_key_is_not_served() -> None:
    cache, _ = _cache()
    looked = cache.lookup("search", Q)
    cache.cache_store.set(looked.key, cache._entry("answer", _answer(), "exa", None), 60)

    assert not cache.lookup("search", Q).hit


def _answer() -> Any:
    from web_router import AnswerResponse

    return AnswerResponse(provider="exa", query=Q["query"], answer="x")


async def test_an_async_store_that_fails_is_a_miss_on_read_and_on_write() -> None:
    class Broken:
        async def get_many(self, keys: list[str]) -> list[Any]:
            raise OSError("down")

        async def set(self, key: str, entry: Any, ttl_s: float) -> None:
            raise OSError("down")

        async def delete(self, keys: list[str]) -> None:
            raise OSError("down")

    cache = Cache(Broken())
    looked = await cache.alookup("search", Q)

    assert (looked.info.status, looked.info.reason) == ("miss", "store_error")
    assert (await cache.astore(looked, _response("brave"), "brave")).reason == "store_error"


def test_a_stale_pointer_costs_one_read_not_two() -> None:
    cache, clock = _cache(per_vendor=True)
    cache.store(cache.lookup("search", Q), _response("brave"), "brave")
    clock.now += 100
    reads: list[list[str]] = []
    get_many = cache.cache_store.get_many
    cache.cache_store.get_many = lambda keys: reads.append(keys) or get_many(keys)  # type: ignore[method-assign]

    cache.lookup("search", Q, max_age=50)

    assert len(reads) == 1


def test_a_stored_response_keeps_no_data_api_matches() -> None:
    from web_router.cache.served import held

    response = _response("brave").model_copy(update={"data_apis": ["a match"]})

    assert held(response).data_apis == []


def test_a_pointer_that_ages_between_two_reads_never_fails_the_lookup() -> None:
    clock = Clock()
    store = MemoryCacheStore(clock=clock)
    cache = Cache(store, clock=clock, per_vendor=True, max_age=10)
    cache.store(cache.lookup("search", Q), _response("brave"), "brave")
    clock.now += 9.5
    get_many = store.get_many

    def ticking(keys: list[str]) -> Any:
        clock.now += 0.3
        return get_many(keys)

    store.get_many = ticking  # type: ignore[method-assign]

    looked = cache.lookup("search", Q)

    assert looked.info.status in {"hit", "miss"}


def test_a_get_or_fetch_hit_is_the_callers_and_its_store_keeps_no_identity() -> None:
    cache, _ = _cache()
    first = _response("brave").model_copy(update={"request_id": "theirs", "raw": {"theirs": True}})
    cache.get_or_fetch("search", Q, lambda: first)
    stored = cache.cache_store.get_many([cache.lookup("search", Q).key])[0]

    hit = cache.get_or_fetch("search", {"query": "NVIDIA Q3 earnings"}, lambda: 1 / 0)

    assert (stored.payload.request_id, stored.payload.raw) == (None, None)
    assert hit.info.status == "hit"
    assert (hit.payload.query, hit.payload.request_id, hit.payload.raw) == ("NVIDIA Q3 earnings", None, None)
    assert (hit.payload.cost_usd, hit.payload.cost_source, hit.payload.cache.status) == (0.0, "cached", "hit")


def test_a_get_or_fetch_miss_returns_the_fetched_response_marked() -> None:
    cache, _ = _cache()

    result = cache.get_or_fetch("search", Q, lambda: _response("brave").model_copy(update={"request_id": "mine"}))

    assert result.payload.request_id == "mine" and result.payload.cache.status == "miss"


def test_a_get_or_fetch_hit_runs_the_checks() -> None:
    cache, _ = _cache(checks=(lambda entry, params: False,))
    cache.get_or_fetch("search", Q, lambda: _response("brave"))

    assert cache.get_or_fetch("search", Q, lambda: _response("exa")).info.reason == "governance"
