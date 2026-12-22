"""The Redis store's own behaviour: one MGET per read, a prefixed SET with its TTL per write, its client."""

from __future__ import annotations

import sys
from typing import Any

import pytest

from tests.cache._stores import Clock, FakeAsyncRedis, FakeRedis, search_entry
from web_router import ConfigurationError
from web_router.cache import AsyncRedisCacheStore, RedisCacheStore


def test_reads_are_one_mget_and_writes_carry_the_prefix_and_ttl() -> None:
    redis = FakeRedis(Clock())
    store = RedisCacheStore(client=redis, prefix="p:")

    store.set("k", search_entry(), 1.5)
    store.get_many(["k", "j"])

    assert redis.calls == [("set", ("p:k", 1_500, False)), ("mget", ["p:k", "p:j"])]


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


def test_a_url_without_the_client_says_how_to_install_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "redis", None)

    with pytest.raises(ConfigurationError, match=r"pip install 'redis>=5\.0\.1'"):
        RedisCacheStore("redis://localhost:6379/0")


def test_a_url_builds_a_client_without_connecting() -> None:
    pytest.importorskip("redis")

    store = RedisCacheStore("redis://localhost:6379/0")

    assert store.client.connection_pool.connection_kwargs["host"] == "localhost"
    store.close()


class _FakeRedisModule:
    def __init__(self, client: Any) -> None:
        self.client = client
        self.urls: list[str] = []

    def from_url(self, url: str) -> Any:
        self.urls.append(url)
        return self.client


def test_a_client_built_from_a_url_is_closed_with_the_store(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = FakeRedis(Clock())
    module = _FakeRedisModule(redis)
    monkeypatch.setattr("web_router.cache.redis._redis_module", lambda *, asyncio: module)

    RedisCacheStore("redis://cache.example:6379/0").close()

    assert module.urls == ["redis://cache.example:6379/0"]
    assert redis.closed is True


async def test_an_async_client_built_from_a_url_is_closed_with_the_store(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = FakeAsyncRedis(Clock())
    monkeypatch.setattr("web_router.cache.redis._redis_module", lambda *, asyncio: _FakeRedisModule(redis))

    await AsyncRedisCacheStore("redis://cache.example:6379/0").aclose()

    assert redis.sync.closed is True


def test_claims_live_apart_from_entries() -> None:
    redis = FakeRedis(Clock())
    RedisCacheStore(client=redis, prefix="p:").claim("k", 1)

    assert list(redis.data) == ["p:claim:k"]


@pytest.mark.parametrize("module", ["redis", "redis.asyncio"])
def test_a_client_that_decodes_replies_to_text_is_refused(module: str) -> None:
    redis = pytest.importorskip(module)
    store = RedisCacheStore if module == "redis" else AsyncRedisCacheStore

    with pytest.raises(ConfigurationError, match="decode_responses"):
        store(client=redis.Redis(decode_responses=True))


def test_a_time_to_live_under_a_millisecond_is_rounded_up() -> None:
    redis = FakeRedis(Clock())
    RedisCacheStore(client=redis).set("k", search_entry(), 0.0001)

    assert redis.calls[0][1][1] == 1
