""":class:`RedisCacheStore` and :class:`AsyncRedisCacheStore`: one cache that several processes or machines
share, on Redis or Valkey. The caller installs the client beside web-router: ``pip install redis``.

Redis expires keys itself and evicts under its own ``maxmemory`` policy, so these stores bound nothing but the
size of one entry. Each read is one ``MGET`` and each write one ``SET`` with the entry's time to live; every key
carries ``prefix``, so the cache can share a database with other data. A ``RedisCluster`` client does not work: one
``MGET`` cannot read keys held by different nodes.
"""

from __future__ import annotations

import asyncio as aio
import math
from typing import Any

from web_router.cache._codec import checked_ttl, decode, encode, positive_bytes
from web_router.constants_cache import (
    CACHE_MAX_ENTRY_BYTES,
    MSG_CACHE_NO_REDIS,
    MSG_CACHE_REDIS_ARGS,
    MSG_CACHE_REDIS_DECODES,
    REDIS_CACHE_PREFIX,
    REDIS_CLAIM_PREFIX,
    REDIS_REQUIREMENT,
)
from web_router.exceptions import ConfigurationError
from web_router.types_cache import CacheEntry


class _RedisBase:
    def __init__(self, url: str | None, client: Any, prefix: str, max_entry_bytes: int, *, asyncio: bool) -> None:
        if (url is None) == (client is None):
            raise ConfigurationError(MSG_CACHE_REDIS_ARGS)
        self.prefix = prefix
        self.max_entry_bytes = positive_bytes("max_entry_bytes", max_entry_bytes)
        # A client built here from the URL is this store's to close; one passed in stays the caller's.
        self._owned = client is None
        self.client: Any = client if client is not None else _redis_module(asyncio=asyncio).from_url(url)
        # Entries are compressed bytes: a client that decodes replies to text fails inside every read.
        if _pool_setting(self.client, "decode_responses"):
            raise ConfigurationError(MSG_CACHE_REDIS_DECODES)

    def _keys(self, keys: list[str]) -> list[str]:
        return [self.prefix + key for key in keys]

    def _write(self, entry: CacheEntry[Any], ttl_s: float) -> tuple[bytes, int]:
        return encode(entry, self.max_entry_bytes), _milliseconds(ttl_s)

    def _claim_key(self, key: str) -> str:
        return self.prefix + REDIS_CLAIM_PREFIX + key


class RedisCacheStore(_RedisBase):
    """A :class:`~web_router.cache.CacheStore` on Redis or Valkey; also :class:`~web_router.cache.CacheClaims`.

    Give it a ``url`` (``redis://`` or ``rediss://``) or a ready ``redis.Redis`` as ``client``.
    """

    def __init__(
        self,
        url: str | None = None,
        *,
        client: Any = None,
        prefix: str = REDIS_CACHE_PREFIX,
        max_entry_bytes: int = CACHE_MAX_ENTRY_BYTES,
    ) -> None:
        super().__init__(url, client, prefix, max_entry_bytes, asyncio=False)

    def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        if not keys:
            return []
        return _decoded(self.client.mget(self._keys(keys)))

    def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        blob, ttl_ms = self._write(entry, ttl_s)
        self.client.set(self.prefix + key, blob, px=ttl_ms)

    def delete(self, keys: list[str]) -> None:
        if keys:
            self.client.delete(*self._keys(keys))

    def claim(self, key: str, ttl_s: float) -> bool:
        return bool(self.client.set(self._claim_key(key), b"", px=_milliseconds(ttl_s), nx=True))

    def close(self) -> None:
        """Close the connection pool when this store built it from a URL."""
        if self._owned:
            self.client.close()


class AsyncRedisCacheStore(_RedisBase):
    """:class:`RedisCacheStore` for :class:`~web_router.AsyncWebRouter`, on ``redis.asyncio``."""

    def __init__(
        self,
        url: str | None = None,
        *,
        client: Any = None,
        prefix: str = REDIS_CACHE_PREFIX,
        max_entry_bytes: int = CACHE_MAX_ENTRY_BYTES,
    ) -> None:
        super().__init__(url, client, prefix, max_entry_bytes, asyncio=True)

    async def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        if not keys:
            return []
        blobs = await self.client.mget(self._keys(keys))
        # On a worker thread, as set() is: parsing or compressing a large page would hold up the event loop.
        return await aio.to_thread(_decoded, blobs)

    async def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        blob, ttl_ms = await aio.to_thread(self._write, entry, ttl_s)
        await self.client.set(self.prefix + key, blob, px=ttl_ms)

    async def delete(self, keys: list[str]) -> None:
        if keys:
            await self.client.delete(*self._keys(keys))

    async def claim(self, key: str, ttl_s: float) -> bool:
        return bool(await self.client.set(self._claim_key(key), b"", px=_milliseconds(ttl_s), nx=True))

    async def aclose(self) -> None:
        """Close the connection pool when this store built it from a URL."""
        if self._owned:
            await self.client.aclose()


def _decoded(blobs: list[bytes | None]) -> list[CacheEntry[Any] | None]:
    return [None if blob is None else decode(blob) for blob in blobs]


def _pool_setting(client: Any, name: str) -> Any:
    pool = getattr(client, "connection_pool", None)
    settings = getattr(pool, "connection_kwargs", None)
    return settings.get(name) if isinstance(settings, dict) else None


def _milliseconds(ttl_s: float) -> int:
    return max(1, math.ceil(checked_ttl(ttl_s) * 1000))


def _redis_module(*, asyncio: bool) -> Any:
    try:
        import redis
        import redis.asyncio
    except ImportError as exc:
        raise ConfigurationError(MSG_CACHE_NO_REDIS.format(requirement=REDIS_REQUIREMENT)) from exc
    return redis.asyncio if asyncio else redis
