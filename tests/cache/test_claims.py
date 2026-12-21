"""Claims: one of several identical calls in flight goes live, and a claim never touches the entry under its key."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._stores import Clock, FakeAsyncRedis, FakeRedis, search_entry
from web_router.cache import (
    AsyncCacheClaims,
    AsyncMemoryCacheStore,
    AsyncRedisCacheStore,
    CacheClaims,
    MemoryCacheStore,
    RedisCacheStore,
)

SYNC = {
    "memory": lambda clock: MemoryCacheStore(clock=clock),
    "redis": lambda clock: RedisCacheStore(client=FakeRedis(clock)),
}
ASYNC = {
    "memory": lambda clock: AsyncMemoryCacheStore(clock=clock),
    "redis": lambda clock: AsyncRedisCacheStore(client=FakeAsyncRedis(clock)),
}


@pytest.mark.parametrize("kind", sorted(SYNC))
def test_a_claim_holds_until_its_ttl_and_leaves_the_entry_alone(kind: str) -> None:
    clock = Clock()
    store: Any = SYNC[kind](clock)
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


@pytest.mark.parametrize("kind", sorted(ASYNC))
async def test_an_async_claim_holds_until_its_ttl_and_leaves_the_entry_alone(kind: str) -> None:
    clock = Clock()
    store: Any = ASYNC[kind](clock)
    assert isinstance(store, AsyncCacheClaims)
    await store.set("k", search_entry(), 60)

    assert await store.claim("k", 5) is True
    assert await store.claim("k", 5) is False
    assert (await store.get_many(["k"]))[0] is not None
    clock.now += 6
    assert await store.claim("k", 5) is True
