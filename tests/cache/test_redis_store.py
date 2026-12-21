"""The Redis store's own behaviour: one MGET per read, a prefixed SET with its TTL per write, and the extra."""

from __future__ import annotations

import sys

import pytest

from tests.cache._stores import Clock, FakeAsyncRedis, FakeRedis, search_entry
from web_router import ConfigurationError
from web_router.cache import AsyncRedisCacheStore, MemoryCacheStore, RedisCacheStore


def test_reads_are_one_mget_and_writes_carry_the_prefix_and_ttl() -> None:
    redis = FakeRedis(Clock())
    store = RedisCacheStore(client=redis, prefix="p:")

    store.set("k", search_entry(), 1.5)
    store.get_many(["k", "j"])

    assert redis.calls == [("set", ("p:k", 1_500, False)), ("mget", ["p:k", "p:j"])]


def test_a_claim_holds_until_its_ttl_runs_out() -> None:
    clock = Clock()
    store = RedisCacheStore(client=FakeRedis(clock))

    assert store.claim("k", 5) is True
    assert store.claim("k", 5) is False
    clock.now += 6
    assert store.claim("k", 5) is True


def test_memory_claims_behave_the_same() -> None:
    clock = Clock()
    store = MemoryCacheStore(clock=clock)

    assert store.claim("k", 5) is True
    assert store.claim("k", 5) is False
    clock.now += 6
    assert store.claim("k", 5) is True


def test_a_client_passed_in_stays_the_callers() -> None:
    redis = FakeRedis(Clock())

    RedisCacheStore(client=redis).close()

    assert redis.closed is False


async def test_the_async_store_closes_only_a_client_it_built() -> None:
    redis = FakeAsyncRedis(Clock())

    await AsyncRedisCacheStore(client=redis).aclose()

    assert redis.sync.closed is False


@pytest.mark.parametrize("kwargs", [{}, {"url": "redis://localhost", "client": object()}])
def test_it_takes_a_url_or_a_client(kwargs: dict[str, object]) -> None:
    with pytest.raises(ConfigurationError, match="url or a client"):
        RedisCacheStore(**kwargs)  # type: ignore[arg-type]


def test_a_url_without_the_extra_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "redis", None)

    with pytest.raises(ConfigurationError, match=r"webrouter\[cache\]"):
        RedisCacheStore("redis://localhost:6379/0")


def test_a_url_builds_a_client_without_connecting() -> None:
    pytest.importorskip("redis")

    store = RedisCacheStore("redis://localhost:6379/0")

    assert store.client.connection_pool.connection_kwargs["host"] == "localhost"
    store.close()
