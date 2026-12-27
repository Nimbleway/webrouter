"""What a router's cache says when it refuses, fails or passes over something; the stores' and the key's messages
are in :mod:`web_router.constants_cache`."""

from __future__ import annotations

from typing import Final

MSG_CACHE_STORE_FAILED: Final = "The cache store failed, and the call went live: %s"
MSG_CACHE_CHECK_FAILED: Final = "The cache check %s failed, and the call went live: %s"
MSG_CACHE_RULE_FAILED: Final = "The cache's max_age rule failed, and the call went live: %s"
MSG_CACHE_BAD_MAX_AGE: Final = "max_age must be None or a number of seconds that is not negative, got {value!r}."
MSG_CACHE_WANTS_ASYNC: Final = (
    "{router} needs an async cache store, and {store} is not one: pass an AsyncCacheStore, or use WebRouter."
)
MSG_CACHE_WANTS_SYNC: Final = (
    "{router} needs a sync cache store, and {store} is not one: pass a CacheStore, or use AsyncWebRouter."
)
MSG_CACHE_NOT_OPENED: Final = "The cache that {source} names could not be opened: {error}"
MSG_CACHE_BAD_URL: Final = (
    "A cache is named by a file path, 'memory' or a redis:// or rediss:// URL, not by another URL."
)
"""Shows none of the URL, which may hold a password."""
MSG_CACHE_REDIS_URL: Final = "cache= takes no Redis URL: pass cache={store}(url) instead."
"""Names no variable, so a router that reads no environment adds no hint about one."""
MSG_CACHE_BAD_ARG: Final = (
    "cache= takes a CacheStore, an AsyncCacheStore, a Cache, a file path or 'memory', got {value!r}."
)
