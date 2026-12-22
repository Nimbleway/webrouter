"""What every built-in store guarantees, sync and async: entries come back typed, and a miss is ``None``."""

from __future__ import annotations

import asyncio
import inspect
import json
import threading
import zlib
from pathlib import Path
from typing import Any

import pytest

from tests.cache._stores import (
    ASYNC_STORES,
    FETCHED,
    SYNC_STORES,
    Clock,
    FakeRedis,
    foreign_entry,
    page_entry,
    search_entry,
)
from web_router.cache import (
    AsyncCacheStore,
    AsyncMemoryCacheStore,
    CacheEntry,
    CacheEntryTooLargeError,
    CachePointer,
    CacheStore,
    ExtractCacheEntry,
    MemoryCacheStore,
    RedisCacheStore,
    SearchCacheEntry,
    SqliteCacheStore,
    entry_from,
)
from web_router.cache._codec import decode, encode


@pytest.fixture(params=sorted(SYNC_STORES))
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Any:
    return SYNC_STORES[request.param](tmp_path, Clock())


@pytest.fixture(params=sorted(ASYNC_STORES))
def async_store(request: pytest.FixtureRequest, tmp_path: Path) -> Any:
    return ASYNC_STORES[request.param](tmp_path, Clock())


def test_built_in_stores_implement_their_protocol(store: Any, async_store: Any) -> None:
    # isinstance on a runtime-checkable protocol checks names only: whether a method is awaited is checked here.
    assert isinstance(store, CacheStore)
    assert isinstance(async_store, AsyncCacheStore)
    for method in ("get_many", "set", "delete"):
        assert not inspect.iscoroutinefunction(getattr(store, method))
        assert inspect.iscoroutinefunction(getattr(async_store, method))


def test_a_search_entry_round_trips_as_a_search_entry(store: Any) -> None:
    entry = search_entry()
    store.set("k", entry, 60)

    [got] = store.get_many(["k"])

    assert type(got) is SearchCacheEntry
    assert got == entry
    assert got.fetched_at == FETCHED


def test_a_page_and_a_pointer_round_trip_typed(store: Any) -> None:
    pointer = CachePointer(vendor="jina", fetched_at=FETCHED, target="k:jina")
    store.set("page", page_entry(10), 60)
    store.set("pointer", pointer, 60)

    page, got_pointer = store.get_many(["page", "pointer"])

    assert type(page) is ExtractCacheEntry
    assert got_pointer == pointer
    assert got_pointer.payload is None


def test_an_unknown_tool_round_trips_as_a_base_entry(store: Any) -> None:
    store.set("serp", foreign_entry(), 60)

    [got] = store.get_many(["serp"])

    assert type(got) is CacheEntry[Any]
    assert got.tool == "serp.google"
    assert got.payload == {"organic": [1, 2]}


def test_a_store_written_outside_the_package_reads_entries_back_typed() -> None:
    typed, foreign = (entry_from(json.loads(entry.model_dump_json())) for entry in (search_entry(), foreign_entry()))

    assert type(typed) is SearchCacheEntry and typed == search_entry()
    assert type(foreign) is CacheEntry[Any] and foreign == foreign_entry()


@pytest.mark.parametrize("change", [{"version": 2}, {"version": None}, {"tool": ["search"]}, {"payload": 1}])
def test_the_public_reader_refuses_what_is_not_an_entry_of_this_version(change: dict[str, Any]) -> None:
    with pytest.raises((ValueError, TypeError)):
        entry_from(search_entry().model_dump(mode="json") | change)


def test_results_follow_the_order_asked_with_none_for_a_miss(store: Any) -> None:
    store.set("a", search_entry("a"), 60)
    store.set("b", search_entry("b"), 60)

    got = store.get_many(["b", "missing", "a", "b"])

    assert [entry and entry.payload.query for entry in got] == ["b", None, "a", "b"]
    assert store.get_many([]) == []


def test_a_write_replaces_and_a_delete_removes(store: Any) -> None:
    store.set("k", search_entry("old"), 60)
    store.set("k", search_entry("new"), 60)
    assert store.get_many(["k"])[0].payload.query == "new"

    store.delete(["k", "never-written"])

    assert store.get_many(["k"]) == [None]


def test_an_entry_past_its_ttl_is_never_returned(tmp_path: Path) -> None:
    for factory in SYNC_STORES.values():
        clock = Clock()
        store = factory(tmp_path / str(id(factory)), clock)
        store.set("k", search_entry(), 10)
        clock.now += 9.9
        assert store.get_many(["k"])[0] is not None
        clock.now += 0.2
        assert store.get_many(["k"]) == [None]


def test_an_oversized_entry_is_refused_and_not_stored(tmp_path: Path) -> None:
    stores = [
        MemoryCacheStore(max_entry_bytes=1_000),
        SqliteCacheStore(tmp_path / "c.db", max_entry_bytes=1_000),
        RedisCacheStore(client=FakeRedis(Clock()), max_entry_bytes=1_000),
    ]
    for store in stores:
        with pytest.raises(CacheEntryTooLargeError) as caught:
            store.set("big", page_entry(4_000), 60)
        assert caught.value.limit == 1_000
        assert store.get_many(["big"]) == [None]


def test_a_returned_entry_is_a_copy_the_caller_may_change(store: Any) -> None:
    store.set("k", search_entry(), 60)
    store.get_many(["k"])[0].payload.results.clear()

    assert len(store.get_many(["k"])[0].payload.results) == 2


async def test_async_stores_round_trip_and_expire(async_store: Any) -> None:
    entry = search_entry()
    await async_store.set("k", entry, 60)
    await async_store.set("serp", foreign_entry(), 60)

    got, foreign, missing = await async_store.get_many(["k", "serp", "missing"])

    assert type(got) is SearchCacheEntry
    assert got == entry
    assert type(foreign) is CacheEntry[Any]
    assert missing is None
    await async_store.delete(["k"])
    assert await async_store.get_many(["k"]) == [None]
    await async_store.aclose()


def test_an_entry_of_another_envelope_version_reads_as_a_miss(tmp_path: Path) -> None:
    store = SqliteCacheStore(tmp_path / "c.db")
    store.set("k", search_entry(), 60)
    newer = search_entry().model_dump_json().replace('"version":1', '"version":2')
    store._db.execute("UPDATE entries SET entry = ? WHERE key = 'k'", (zlib.compress(newer.encode()),))

    assert store.get_many(["k"]) == [None]


def test_a_damaged_entry_reads_as_a_miss_and_the_log_holds_no_content(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = SqliteCacheStore(tmp_path / "c.db")
    store.set("k", search_entry("secret query"), 60)
    store._db.execute("UPDATE entries SET entry = ? WHERE key = 'k'", (b"not zlib",))

    assert store.get_many(["k"]) == [None]
    assert "secret query" not in caplog.text
    assert "could not be read" in caplog.text


def test_fetched_at_must_carry_a_time_zone() -> None:
    with pytest.raises(ValueError, match="timezone"):
        SearchCacheEntry(vendor="brave", fetched_at=FETCHED.replace(tzinfo=None), payload=search_entry().payload)


@pytest.mark.parametrize("ttl", [0, -1, float("inf"), True])
def test_a_ttl_that_is_not_a_positive_number_is_refused(store: Any, ttl: float) -> None:
    with pytest.raises(ValueError, match="ttl_s"):
        store.set("k", search_entry(), ttl)


def test_a_rewritten_key_is_counted_once(tmp_path: Path) -> None:
    store = MemoryCacheStore()
    store.set("k", page_entry(2_000), 60)
    once = store.size_bytes
    store.set("k", page_entry(2_000), 60)

    assert abs(store.size_bytes - once) < 100


def test_a_text_reply_from_a_client_reads_as_a_miss() -> None:
    # A Redis client built with decode_responses=True hands back str, which is no entry.
    redis = FakeRedis(Clock())
    store = RedisCacheStore(client=redis)
    store.set("k", search_entry(), 60)
    redis.data["webrouter:cache:k"] = ("text", redis.data["webrouter:cache:k"][1])  # type: ignore[assignment]

    assert store.get_many(["k"]) == [None]


def test_an_entry_whose_tool_is_not_a_string_reads_as_a_miss(tmp_path: Path) -> None:
    store = SqliteCacheStore(tmp_path / "c.db")
    store.set("k", search_entry(), 60)
    store._db.execute(
        "UPDATE entries SET entry = ? WHERE key = 'k'", (zlib.compress(b'{"version":1,"tool":["search"]}'),)
    )

    assert store.get_many(["k"]) == [None]


def test_the_scope_an_entry_was_keyed_under_round_trips(store: Any) -> None:
    entry = search_entry().model_copy(update={"scope": "team-7"})
    store.set("k", entry, 60)

    assert store.get_many(["k"])[0].scope == "team-7"


def test_more_keys_than_one_statement_takes_are_all_read_and_deleted(store: Any) -> None:
    keys = [f"k{n}" for n in range(1_100)]
    for key in keys:
        store.set(key, search_entry(key, results=1), 60)

    assert [entry.payload.query for entry in store.get_many(keys)] == keys
    store.delete(keys)
    assert store.get_many(keys) == [None] * len(keys)


def test_an_entry_is_held_to_its_expanded_size_on_write_and_on_read(
    store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A page of one repeated letter compresses to almost nothing, so max_entry_bytes alone would let it through.
    entry = search_entry("a" * 50_000)
    store.set("before", entry, 60)
    monkeypatch.setattr("web_router.cache._codec.CACHE_MAX_EXPANDED_BYTES", 10_000)

    with pytest.raises(CacheEntryTooLargeError) as caught:
        store.set("after", entry, 60)

    assert caught.value.limit == 10_000
    assert caught.value.size > 50_000
    assert store.get_many(["before", "after"]) == [None, None]


def test_an_entry_of_exactly_the_expanded_limit_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = search_entry()
    monkeypatch.setattr("web_router.cache._codec.CACHE_MAX_EXPANDED_BYTES", len(entry.model_dump_json().encode()))
    store = MemoryCacheStore()
    store.set("k", entry, 60)

    assert store.get_many(["k"]) == [entry]


@pytest.mark.parametrize(
    "blob",
    [zlib.compress(b"[" * 200_000), zlib.compress(search_entry().model_dump_json().encode())[:-20], b""],
    ids=["nested too deep", "cut short", "empty"],
)
def test_a_blob_that_cannot_be_parsed_reads_as_a_miss(blob: bytes) -> None:
    assert decode(blob) is None


@pytest.mark.parametrize("kind", ["memory", "redis"])
async def test_an_async_store_compresses_and_parses_off_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    threads: list[int] = []

    def on_thread(call: Any) -> Any:
        def recorded(*args: Any) -> Any:
            threads.append(threading.get_ident())
            return call(*args)

        return recorded

    monkeypatch.setattr(f"web_router.cache.{kind}.encode", on_thread(encode))
    monkeypatch.setattr("web_router.cache._codec.decode", on_thread(decode))
    store = ASYNC_STORES[kind](tmp_path, Clock())

    await store.set("k", search_entry(), 60)
    assert (await store.get_many(["k"]))[0] is not None

    assert len(threads) == 2
    assert threading.get_ident() not in threads


async def test_a_cancelled_memory_write_never_lands_later(monkeypatch: pytest.MonkeyPatch) -> None:
    encoding, finish = threading.Event(), threading.Event()

    def slow(*args: Any) -> bytes:
        encoding.set()
        finish.wait(5)
        return encode(*args)

    monkeypatch.setattr("web_router.cache.memory.encode", slow)
    store = AsyncMemoryCacheStore()
    write = asyncio.create_task(store.set("k", search_entry(), 60))
    while not encoding.is_set():
        await asyncio.sleep(0.01)
    write.cancel()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await write
    await asyncio.sleep(0.05)

    assert await store.get_many(["k"]) == [None]
