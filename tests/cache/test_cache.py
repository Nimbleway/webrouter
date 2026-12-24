"""``Cache`` on its own, as a service without a router uses it: freshness, per-vendor entries, lookup and store."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from tests.cache._stores import cache_of, response
from web_router import AnswerResponse
from web_router.cache import AsyncMemoryCacheStore, Cache, MemoryCacheStore, SearchCacheEntry
from web_router.types_cache import AnswerCacheEntry

Q = {"query": "nvidia q3 earnings"}


def test_a_stored_response_comes_back_typed_on_the_next_lookup() -> None:
    cache, _ = cache_of()
    cache.store(cache.lookup("search", Q), response("brave"), "brave")

    looked = cache.lookup("search", Q)

    assert looked.info.status == "hit"
    assert type(looked.entry) is SearchCacheEntry and looked.entry.vendor == "brave"


async def test_alookup_and_astore_on_an_async_store() -> None:
    cache = Cache(AsyncMemoryCacheStore())
    await cache.astore(await cache.alookup("search", Q), response("brave"), "brave")

    assert (await cache.alookup("search", Q)).info.status == "hit"


def test_freshness_is_the_smallest_of_the_calls_the_rule_and_the_ceiling() -> None:
    cache, clock = cache_of(max_age=lambda tool, params: 100.0 if params.get("index") == "news" else 1_000.0)
    news = {**Q, "index": "news"}
    cache.store(cache.lookup("search", news), response("brave").model_copy(update={"index": "news"}), "brave")
    cache.store(cache.lookup("search", Q), response("brave"), "brave")
    clock.now += 150

    assert cache.lookup("search", news).info.status == "miss"
    assert cache.lookup("search", Q).info.status == "hit"
    assert cache.lookup("search", Q, max_age=120).info.status == "miss"


def test_entries_are_written_with_the_ceiling_as_their_ttl() -> None:
    cache, clock = cache_of(ceiling_s=500)
    cache.store(cache.lookup("search", Q), response("brave"), "brave")
    clock.now += 501

    assert cache.cache_store.get_many([cache.lookup("search", Q).key]) == [None]


@pytest.mark.parametrize("vendor", [None, "brave", "exa"])
def test_a_short_list_answers_its_own_call_again_and_never_one_for_more(vendor: str | None) -> None:
    cache, _ = cache_of()
    cache.store(cache.lookup("search", Q, requested=10), response("brave", results=4), "brave")

    served = [cache.lookup("search", Q, requested=wanted, vendor=vendor).hit for wanted in (4, 5, 10, 11, None)]

    again = vendor != "exa"  # four may be all that brave returns, so a call that names another vendor goes live
    assert served == [True, again, again, False, False]


def test_a_list_fetched_with_no_count_serves_the_same_call_and_no_more_than_it_holds() -> None:
    cache, _ = cache_of()
    cache.store(cache.lookup("search", Q), response("brave", results=4), "brave")

    assert [cache.lookup("search", Q, requested=wanted).hit for wanted in (4, 5, None)] == [True, False, True]


def test_an_uncacheable_call_is_a_bypass_and_stores_nothing() -> None:
    cache, _ = cache_of()
    looked = cache.lookup("search", {**Q, "provider_options": {"x": 1}})

    assert (looked.info.status, looked.info.reason) == ("bypass", "provider_options")
    assert cache.store(looked, response("brave"), "brave").status == "bypass"
    assert cache.cache_store.size_bytes == 0


@pytest.mark.parametrize("max_age", [-1, float("nan"), True])
def test_a_max_age_that_is_not_a_number_of_seconds_is_refused(max_age: Any) -> None:
    cache, _ = cache_of()

    with pytest.raises(ValueError, match="max_age"):
        cache.lookup("search", Q, max_age=max_age)


def test_a_cache_rule_that_fails_is_a_bypass_not_an_error() -> None:
    def rule(tool: str, params: Any) -> float:
        raise KeyError("index")

    cache, _ = cache_of(max_age=rule)

    looked = cache.lookup("search", Q)

    assert (looked.info.status, looked.info.reason) == ("bypass", "max_age_rule")


@pytest.mark.parametrize("max_age", [-5, float("inf"), "1h"])
def test_a_cache_refuses_a_default_max_age_that_is_not_seconds(max_age: Any) -> None:
    with pytest.raises(ValueError, match="max_age"):
        Cache(MemoryCacheStore(), max_age=max_age)


def test_an_entry_of_another_tool_under_the_same_key_is_not_served() -> None:
    cache, _ = cache_of()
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
    assert (await cache.astore(looked, response("brave"), "brave")).reason == "store_error"
