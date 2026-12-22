"""Claims: one of several identical calls in flight goes live, and a claim never touches the entry under its key."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.cache._stores import ASYNC_STORES, SYNC_STORES, Clock, search_entry
from web_router.cache import (
    AsyncCacheClaims,
    CacheClaims,
    MemoryCacheStore,
)

KINDS = ["memory", "redis"]


@pytest.mark.parametrize("kind", KINDS)
def test_a_claim_holds_until_its_ttl_and_leaves_the_entry_alone(tmp_path: Path, kind: str) -> None:
    clock = Clock()
    store: Any = SYNC_STORES[kind](tmp_path, clock)
    assert isinstance(store, CacheClaims)
    store.set("k", search_entry(), 60)

    # An entry too old for one call is still stored: claiming its refresh must not depend on it.
    assert store.claim("k", 5) is True
    assert store.claim("k", 5) is False
    assert store.get_many(["k"])[0] is not None
    store.delete(["k"])
    assert store.claim("k", 5) is False
    clock.now += 6
    assert store.claim("k", 5) is True


@pytest.mark.parametrize("kind", KINDS)
async def test_an_async_claim_holds_until_its_ttl_and_leaves_the_entry_alone(tmp_path: Path, kind: str) -> None:
    clock = Clock()
    store: Any = ASYNC_STORES[kind](tmp_path, clock)
    assert isinstance(store, AsyncCacheClaims)
    await store.set("k", search_entry(), 60)

    assert await store.claim("k", 5) is True
    assert await store.claim("k", 5) is False
    assert (await store.get_many(["k"]))[0] is not None
    clock.now += 6
    assert await store.claim("k", 5) is True


def test_expired_claims_are_dropped_when_nothing_is_ever_written() -> None:
    clock = Clock()
    store = MemoryCacheStore(clock=clock)
    for n in range(1_000):
        store.claim(f"k{n}", 5)
        clock.now += 6

    assert len(store._claims) <= 100
