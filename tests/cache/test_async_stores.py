"""What only the async stores do: compress and parse off the event loop, and drop a cancelled write."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from tests.cache._stores import (
    ASYNC_STORES,
    Clock,
    search_entry,
)
from web_router.cache import (
    AsyncMemoryCacheStore,
)
from web_router.cache._codec import decode, encode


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
