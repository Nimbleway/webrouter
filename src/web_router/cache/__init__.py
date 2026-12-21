"""WebRouter OSS's response cache: the store interface, the entries it holds, and the built-in stores.

A store is any object with :class:`CacheStore`'s three methods (or :class:`AsyncCacheStore`'s, awaited). Built in:

- :class:`MemoryCacheStore` / :class:`AsyncMemoryCacheStore`: this process only, for tests and notebooks.
- :class:`SqliteCacheStore` / :class:`AsyncSqliteCacheStore`: one file, for one machine.
- :class:`RedisCacheStore` / :class:`AsyncRedisCacheStore`: Redis or Valkey, shared by several processes;
  the ``cache`` extra installs the client.

An opt-in cache keeps the text of every query and page it stores, which a router without one never does.
"""

from __future__ import annotations

from web_router.cache.key import (
    KeyParams,
    cache_key,
    cache_methods,
    key_document,
    register_cache_method,
    unregister_cache_method,
)
from web_router.cache.memory import AsyncMemoryCacheStore, MemoryCacheStore
from web_router.cache.protocols import AsyncCacheClaims, AsyncCacheStore, CacheClaims, CacheStore
from web_router.cache.redis import AsyncRedisCacheStore, RedisCacheStore
from web_router.cache.sqlite import AsyncSqliteCacheStore, SqliteCacheStore
from web_router.exceptions_cache import CacheEntryTooLargeError, UncacheableCallError
from web_router.types_cache import (
    AnyCacheEntry,
    CacheEntry,
    CacheInfo,
    CachePointer,
    ExtractCacheEntry,
    SearchCacheEntry,
)

__all__ = [
    "AnyCacheEntry",
    "AsyncCacheClaims",
    "AsyncCacheStore",
    "AsyncMemoryCacheStore",
    "AsyncRedisCacheStore",
    "AsyncSqliteCacheStore",
    "CacheClaims",
    "CacheEntry",
    "CacheEntryTooLargeError",
    "CacheInfo",
    "CachePointer",
    "CacheStore",
    "ExtractCacheEntry",
    "KeyParams",
    "MemoryCacheStore",
    "RedisCacheStore",
    "SearchCacheEntry",
    "SqliteCacheStore",
    "UncacheableCallError",
    "cache_key",
    "cache_methods",
    "key_document",
    "register_cache_method",
    "unregister_cache_method",
]
