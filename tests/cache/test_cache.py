"""``Cache`` on its own, as a service without a router uses it: freshness, per-vendor entries, lookup and store."""

from __future__ import annotations

from datetime import UTC, datetime
from threading import Lock
from typing import Any

import pytest
from pydantic import BaseModel

from tests.cache._stores import Clock
from web_router import AnswerResponse, ExtractedDocument, SearchResponse, SearchResult
from web_router.cache import AsyncMemoryCacheStore, Cache, MemoryCacheStore, SearchCacheEntry
from web_router.cache.caller import held
from web_router.types_cache import AnswerCacheEntry
from web_router.types_cache_info import CacheInfo
from web_router.types_decision import DecisionRecord

Q = {"query": "nvidia q3 earnings"}


def _response(vendor: str, results: int = 1) -> SearchResponse:
    found = [SearchResult(url=f"https://example.com/{n}") for n in range(results)]
    return SearchResponse(provider=vendor, query=Q["query"], results=found)


def _cache(**kwargs: Any) -> tuple[Cache, Clock]:
    clock = Clock()
    return Cache(MemoryCacheStore(clock=clock), clock=clock, **kwargs), clock


def test_a_stored_response_comes_back_typed_on_the_next_lookup() -> None:
    cache, _ = _cache()
    cache.store(cache.lookup("search", Q), _response("brave"), "brave")

    looked = cache.lookup("search", Q)

    assert looked.info.status == "hit"
    assert type(looked.entry) is SearchCacheEntry and looked.entry.vendor == "brave"


async def test_alookup_and_astore_on_an_async_store() -> None:
    cache = Cache(AsyncMemoryCacheStore())
    await cache.astore(await cache.alookup("search", Q), _response("brave"), "brave")

    assert (await cache.alookup("search", Q)).info.status == "hit"


def test_freshness_is_the_smallest_of_the_calls_the_rule_and_the_ceiling() -> None:
    cache, clock = _cache(max_age=lambda tool, params: 100.0 if params.get("index") == "news" else 1_000.0)
    news = {**Q, "index": "news"}
    cache.store(cache.lookup("search", news), _response("brave").model_copy(update={"index": "news"}), "brave")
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


def test_a_stored_list_serves_only_a_count_it_holds() -> None:
    cache, _ = _cache()
    cache.store(cache.lookup("search", Q, requested=10), _response("brave", results=4), "brave")
    default = {**Q, "country": "US"}
    cache.store(cache.lookup("search", default), _response("brave", results=4), "brave")

    assert [cache.lookup("search", Q, requested=wanted).hit for wanted in (3, 4, 5, 10, None)] == [
        *(True, True),
        *(False, False, False),  # four may be all there is, or all the vendor returns; no count is its own default
    ]
    assert [cache.lookup("search", default, requested=wanted).hit for wanted in (4, 5, None)] == [True, False, True]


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
    answer = AnswerResponse(provider="exa", query=Q["query"], answer="x")
    fetched_at = datetime.fromtimestamp(cache._clock(), UTC)
    cache.cache_store.set(looked.key, AnswerCacheEntry(vendor="exa", fetched_at=fetched_at, payload=answer), 60)

    assert not cache.lookup("search", Q).hit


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
    response = _response("brave").model_copy(update={"data_apis": ["a match"]})

    assert held(response).data_apis == []


def test_a_registered_tools_own_model_keeps_every_field() -> None:
    class Listing(BaseModel):
        raw: str
        cost_usd: float
        request_id: str

    listing = Listing(raw="<html>", cost_usd=12.5, request_id="order-7")

    assert held(listing) == listing and held(listing) is not listing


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


def test_a_stored_response_keeps_no_callers_identity() -> None:
    cache, _ = _cache()
    theirs = {
        "request_id": "theirs",
        "raw": {"theirs": True},
        "decision": DecisionRecord.model_construct(),
        "elapsed_s": 1.5,
        "cost_usd": 0.01,
        "cost_source": "stated",
        "cache": CacheInfo(status="miss"),
    }
    first = _response("brave").model_copy(update=theirs)
    cache.store(cache.lookup("search", Q), first, "brave")

    stored = cache.lookup("search", Q).entry

    assert stored is not None and [getattr(stored.payload, name) for name in theirs] == [None] * len(theirs)


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_a_response_that_cannot_be_copied_is_not_stored_and_never_fails_the_call(asynchronous: bool) -> None:
    page = ExtractedDocument(url="https://example.com/", content="x", format="markdown", extra={"lock": Lock()})
    params = {"url": page.url, "format": "markdown"}
    if asynchronous:
        cache = Cache(AsyncMemoryCacheStore())
        info = await cache.astore(await cache.alookup("extract", params), page, "jina")
    else:
        cache = Cache(MemoryCacheStore())
        info = cache.store(cache.lookup("extract", params), page, "jina")

    assert (info.status, info.reason) == ("miss", "store_error")


def test_an_answer_the_vendor_stopped_early_or_an_error_page_is_never_stored() -> None:
    cache, _ = _cache()
    partial = AnswerResponse(provider="you", query="q", answer="half", outcome="partial")
    blocked = ExtractedDocument(url="https://example.com/", content="Access denied", format="markdown", status_code=403)
    page = {"url": "https://example.com/", "format": "markdown"}

    cache.store(cache.lookup("answer", Q), partial, "you")
    cache.store(cache.lookup("extract", page), blocked, "jina")

    assert cache.lookup("answer", Q).info.status == "miss"
    assert cache.lookup("extract", page).info.status == "miss"
