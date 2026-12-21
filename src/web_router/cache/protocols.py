"""The store interface: :class:`CacheStore` and :class:`AsyncCacheStore`, and the optional claims beside them.

Any object with these methods is a backend; the cache never knows where entries live. Keys arrive already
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
        """The entry under each key, in order; ``None`` for a key with none, or one past its ``ttl_s``."""
        ...

    def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        """Keep ``entry`` under ``key`` for ``ttl_s`` seconds, replacing what was there."""
        ...

    def delete(self, keys: list[str]) -> None:
        """Remove every entry under ``keys``; a key with none is not an error."""
        ...


@runtime_checkable
class AsyncCacheStore(Protocol):
    """An asynchronous store, for :class:`~web_router.AsyncWebRouter`: :class:`CacheStore`'s methods, awaited."""

    async def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        """The entry under each key, in order; ``None`` for a key with none, or one past its ``ttl_s``."""
        ...

    async def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        """Keep ``entry`` under ``key`` for ``ttl_s`` seconds, replacing what was there."""
        ...

    async def delete(self, keys: list[str]) -> None:
        """Remove every entry under ``keys``; a key with none is not an error."""
        ...


@runtime_checkable
class CacheClaims(Protocol):
    """Optional, beside a store: lets one of several identical calls in flight go live while the rest wait."""

    def claim(self, key: str, ttl_s: float) -> bool:
        """Claim ``key`` for ``ttl_s`` seconds: ``True`` for the first caller, ``False`` while that claim holds."""
        ...


@runtime_checkable
class AsyncCacheClaims(Protocol):
    """:class:`CacheClaims`, awaited."""

    async def claim(self, key: str, ttl_s: float) -> bool:
        """Claim ``key`` for ``ttl_s`` seconds: ``True`` for the first caller, ``False`` while that claim holds."""
        ...
