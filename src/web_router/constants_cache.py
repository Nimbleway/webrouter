"""The response cache's defaults and messages: what :mod:`web_router.cache` reads by name.

Kept apart so :mod:`web_router.constants` stops growing. It imports nothing of ours.
"""

from __future__ import annotations

from typing import Final

REDIS_REQUIREMENT: Final = "redis>=5.0.1"
"""What a caller installs beside the wheel for :class:`~web_router.cache.RedisCacheStore`. No extra declares it:
the wheel depends on no server package. 5.0.0's asyncio client has no ``aclose()``."""

CACHE_ENTRY_VERSION: Final = 1
"""The envelope version a store writes; an entry of another version reads as a miss, never as a guess."""

MEMORY_CACHE_MAX_BYTES: Final = 100_000_000
"""What :class:`~web_router.cache.MemoryCacheStore` holds before it evicts, counted in compressed bytes."""

SQLITE_CACHE_MAX_BYTES: Final = 500_000_000
"""What :class:`~web_router.cache.SqliteCacheStore` holds before it evicts, counted in database pages in use: the
compressed entries plus their rows and indexes, so slightly fewer entries fit than their own sizes add up to."""

CACHE_MAX_ENTRY_BYTES: Final = 5_000_000
"""The largest compressed entry a built-in store keeps; a larger one is refused, and the call reports why."""

CACHE_MAX_EXPANDED_BYTES: Final = 100_000_000
"""The largest entry a built-in store writes or reads, counted as JSON before compression, whatever its
``max_entry_bytes``: a few compressed megabytes can expand a thousandfold, and every read would pay for it."""

CACHE_EVICT_TO: Final = 0.9
"""Past its cap a store evicts until it holds this fraction of it, so one write does not evict on every call."""

CACHE_SWEEP_EVERY: Final = 100
"""Writes between two sweeps of expired entries; SQLite also sweeps when it opens."""

CACHE_SWEEP_BATCH: Final = 500
"""Rows one statement of a sweep or an eviction deletes, so a large sweep never holds the file for long."""

CACHE_SQLITE_BUSY_TIMEOUT_S: Final = 5.0
"""How long a write waits for another process holding the same SQLite file before it fails, and the call goes live."""

CACHE_SQLITE_WAL_BYTES: Final = 4_000_000
"""What SQLite's write-ahead log is trimmed back to, or a tenth of ``max_bytes`` when that is less."""

CACHE_SQLITE_OPEN_RETRY_S: Final = 0.05
"""How long opening a new SQLite file waits before it tries again while another process is setting it up."""

CACHE_SQLITE_FOLDER_MODE: Final = 0o700
CACHE_SQLITE_FILE_MODE: Final = 0o600
"""The modes a SQLite cache's folder, when made here, and file are created with: the owner's alone."""

SQLITE_CACHE_MIN_BYTES: Final = 100_000
"""The smallest ``max_bytes`` a SQLite store takes: below it the empty schema alone would fill the cap."""

CACHE_SQLITE_MEMORY: Final = ":memory:"
"""The path that opens a SQLite cache in memory, for tests: SQLite's own name for one."""

REDIS_CACHE_PREFIX: Final = "webrouter:cache:"
"""What :class:`~web_router.cache.RedisCacheStore` puts before every key, so the cache can share a database."""

CACHE_REDIS_TIMEOUT_S: Final = 1.0
"""How long a Redis client built from a URL waits to connect, and for each reply, before the call goes live: older
clients wait forever by default."""

CACHE_LOGGER: Final = "web_router.cache"

MSG_CACHE_NO_REDIS: Final = (
    "RedisCacheStore needs the redis client, which is installed apart from web-router: pip install '{requirement}'"
)
MSG_CACHE_REDIS_ARGS: Final = "RedisCacheStore takes a url or a client, not both and not neither."
MSG_CACHE_REDIS_DECODES: Final = (
    "RedisCacheStore needs a client that returns bytes: build it without decode_responses=True."
)
MSG_CACHE_TOO_LARGE: Final = "The entry is {size} bytes, over the {limit} this store takes for one entry."
MSG_CACHE_BAD_LIMIT: Final = "{name} must be a positive number of bytes, got {value!r}."
MSG_CACHE_SQLITE_TOO_SMALL: Final = "SqliteCacheStore needs max_bytes of at least {floor}, got {value!r}."
MSG_CACHE_BAD_TTL: Final = "ttl_s must be a positive number of seconds, got {value!r}."
MSG_CACHE_UNMARKED: Final = "A SQLite cache could not record a read, so eviction may drop entries still in use: %s"
CACHE_UNREADABLE_SIZE: Final = "cut short, or too large once expanded"
MSG_CACHE_OTHER_VERSION: Final = "Not a cache entry of the version this package reads."
MSG_CACHE_UNREADABLE: Final = "A cache entry could not be read and was treated as a miss: %s"
