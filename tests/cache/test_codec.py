"""Reading entries back: what cannot be read is a miss, the expanded size is bounded, and an outside store's reader."""

from __future__ import annotations

import json
import zlib
from pathlib import Path
from typing import Any

import pytest

from tests.cache._stores import (
    Clock,
    FakeRedis,
    foreign_entry,
    search_entry,
)
from web_router.cache import (
    CacheEntry,
    CacheEntryTooLargeError,
    MemoryCacheStore,
    RedisCacheStore,
    SearchCacheEntry,
    SqliteCacheStore,
    entry_from,
)
from web_router.cache._codec import decode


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


@pytest.mark.parametrize(
    "blob",
    [zlib.compress(b"[" * 200_000), zlib.compress(search_entry().model_dump_json().encode())[:-20], b""],
    ids=["nested too deep", "cut short", "empty"],
)
def test_a_blob_that_cannot_be_parsed_reads_as_a_miss(blob: bytes) -> None:
    assert decode(blob) is None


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


def test_a_store_written_outside_the_package_reads_entries_back_typed() -> None:
    typed, foreign = (entry_from(json.loads(entry.model_dump_json())) for entry in (search_entry(), foreign_entry()))

    assert type(typed) is SearchCacheEntry and typed == search_entry()
    assert type(foreign) is CacheEntry[Any] and foreign == foreign_entry()


@pytest.mark.parametrize(
    "change",
    [{"version": 2}, {"version": None}, {"version": True}, {"version": 1.0}, {"tool": ["search"]}, {"payload": 1}],
)
def test_the_public_reader_refuses_what_is_not_an_entry_of_this_version(change: dict[str, Any]) -> None:
    with pytest.raises((ValueError, TypeError)):
        entry_from(search_entry().model_dump(mode="json") | change)
