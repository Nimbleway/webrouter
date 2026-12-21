"""The result cache's defaults, extra and messages: what :mod:`web_router.cache` reads by name.

Kept apart so :mod:`web_router.constants` stops growing. It imports nothing of ours.
"""

from __future__ import annotations

from typing import Final

EXTRA_CACHE: Final = "cache"
"""The extra that installs the Redis client, for :class:`~web_router.cache.RedisCacheStore`.

The fourth exception to extras named after methods: a place to keep results, not a method.
"""

CACHE_ENTRY_VERSION: Final = 1
"""The envelope version a store writes; an entry of another version reads as a miss, never as a guess."""

MEMORY_CACHE_MAX_BYTES: Final = 100_000_000
"""What :class:`~web_router.cache.MemoryCacheStore` holds before it evicts, counted in compressed bytes."""

SQLITE_CACHE_MAX_BYTES: Final = 500_000_000
"""What :class:`~web_router.cache.SqliteCacheStore` holds before it evicts, counted in compressed bytes."""

CACHE_MAX_ENTRY_BYTES: Final = 5_000_000
"""The largest compressed entry a built-in store keeps; a larger one is refused, and the call reports why."""

CACHE_EVICT_TO: Final = 0.9
"""Past its cap a store evicts until it holds this fraction of it, so one write does not evict on every call."""

CACHE_SWEEP_EVERY: Final = 100
"""Writes between two sweeps of expired entries; a store also sweeps once when it opens."""

CACHE_SWEEP_BATCH: Final = 500
"""Rows one statement of a sweep or an eviction deletes, so a large sweep never holds the file for long."""

CACHE_SQLITE_BUSY_TIMEOUT_S: Final = 5.0
"""How long a write waits for another process holding the same SQLite file before it fails, and the call goes live."""

CACHE_SQLITE_MEMORY: Final = ":memory:"
"""The path that opens a SQLite cache in memory, for tests: SQLite's own name for one."""

REDIS_CACHE_PREFIX: Final = "webrouter:cache:"
"""What :class:`~web_router.cache.RedisCacheStore` puts before every key, so the cache can share a database."""

CACHE_LOGGER: Final = "web_router.cache"

MSG_CACHE_NO_REDIS: Final = (
    "RedisCacheStore needs the redis client, which the '{extra}' extra installs: pip install 'webrouter[{extra}]'"
)
MSG_CACHE_REDIS_ARGS: Final = "RedisCacheStore takes a url or a client, not both and not neither."
MSG_CACHE_TOO_LARGE: Final = "The entry is {size} bytes compressed, over this store's max_entry_bytes of {limit}."
MSG_CACHE_BAD_LIMIT: Final = "{name} must be a positive number of bytes, got {value!r}."
MSG_CACHE_BAD_TTL: Final = "ttl_s must be a positive number of seconds, got {value!r}."
CACHE_UNREADABLE_VERSION: Final = "another envelope version"
MSG_CACHE_UNREADABLE: Final = "A cache entry could not be read and was treated as a miss: %s"
