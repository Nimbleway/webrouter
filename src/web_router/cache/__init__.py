"""WebRouter OSS's response cache: the store interface, the entries it holds, and the built-in stores.

A :class:`Cache` pairs a store with a scope and a freshness rule, and works with or without a router.
A store is any object with :class:`CacheStore`'s three methods (or :class:`AsyncCacheStore`'s, awaited). It reads an
entry back with :func:`entry_from`, and refuses one with :class:`CacheEntryTooLargeError`. Built in:

- :class:`MemoryCacheStore` / :class:`AsyncMemoryCacheStore`: this process only, for tests and notebooks.
- :class:`SqliteCacheStore` / :class:`AsyncSqliteCacheStore`: one file, for one machine.
- :class:`RedisCacheStore` / :class:`AsyncRedisCacheStore`: Redis or Valkey, shared by several processes;
  the caller installs the ``redis`` client beside web-router.

An opt-in cache keeps the text of every query and page it stores, which a router without one never does.
"""

from __future__ import annotations

from web_router.cache.cache import Cache, MaxAgeRule
from web_router.cache.key import (
    KeyParams,
    cache_key,
    cache_tools,
    key_document,
    register_cache_tool,
    unregister_cache_tool,
)
from web_router.cache.lookup import CacheLookup
from web_router.cache.memory import AsyncMemoryCacheStore, MemoryCacheStore
from web_router.cache.protocols import AsyncCacheStore, CacheStore
from web_router.cache.redis import AsyncRedisCacheStore, RedisCacheStore
from web_router.cache.sqlite import AsyncSqliteCacheStore, SqliteCacheStore
from web_router.exceptions_cache import CacheEntryTooLargeError, UncacheableCallError
from web_router.types_cache import (
    AnswerCacheEntry,
    AnyCacheEntry,
    CacheEntry,
    CacheInfo,
    CachePointer,
    ExtractCacheEntry,
    SearchCacheEntry,
    entry_from,
)

__all__ = [
    "AnswerCacheEntry",
    "AnyCacheEntry",
    "AsyncCacheStore",
    "AsyncMemoryCacheStore",
    "AsyncRedisCacheStore",
    "AsyncSqliteCacheStore",
    "Cache",
    "CacheEntry",
    "CacheEntryTooLargeError",
    "CacheInfo",
    "CacheLookup",
    "CachePointer",
    "CacheStore",
    "ExtractCacheEntry",
    "KeyParams",
    "MaxAgeRule",
    "MemoryCacheStore",
    "RedisCacheStore",
    "SearchCacheEntry",
    "SqliteCacheStore",
    "UncacheableCallError",
    "cache_key",
    "cache_tools",
    "entry_from",
    "key_document",
    "register_cache_tool",
    "unregister_cache_tool",
]
