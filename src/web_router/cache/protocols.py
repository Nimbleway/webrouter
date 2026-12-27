"""The store interface: :class:`CacheStore` and :class:`AsyncCacheStore`.

Any object with these methods is a store; the cache never knows where entries live. Keys arrive already
hashed, so a store never sees query text in one, and a store never decides freshness: it keeps an entry until
``ttl_s`` runs out, and the caller checks ``fetched_at`` against what the call allows.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from web_router.types_cache import CacheEntry


@runtime_checkable
class CacheStore(Protocol):
    """A synchronous store, for :class:`~web_router.WebRouter`."""

    def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        """The entry under each key, in order; ``None`` for a key with none, or one past its ``ttl_s``.

        Each is built with :func:`~web_router.cache.entry_from`, so its payload comes back typed; one that cannot be
        read, from another envelope version say, is ``None``.
        """
        ...

    def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        """Keep ``entry`` under ``key`` for ``ttl_s`` seconds, replacing what was there.

        Raise :class:`~web_router.cache.CacheEntryTooLargeError` to refuse an entry too large to keep.
        """
        ...

    def delete(self, keys: list[str]) -> None:
        """Remove every entry under ``keys``; a key with none is not an error."""
        ...


@runtime_checkable
class AsyncCacheStore(Protocol):
    """An asynchronous store, for :class:`~web_router.AsyncWebRouter`: :class:`CacheStore`'s methods, awaited."""

    async def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        """The entry under each key, in order; ``None`` for a key with none, or one past its ``ttl_s``.

        Each is built with :func:`~web_router.cache.entry_from`, so its payload comes back typed; one that cannot be
        read, from another envelope version say, is ``None``.
        """
        ...

    async def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        """Keep ``entry`` under ``key`` for ``ttl_s`` seconds, replacing what was there.

        Raise :class:`~web_router.cache.CacheEntryTooLargeError` to refuse an entry too large to keep.
        """
        ...

    async def delete(self, keys: list[str]) -> None:
        """Remove every entry under ``keys``; a key with none is not an error."""
        ...
