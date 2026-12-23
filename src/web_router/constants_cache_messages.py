"""What the cache says when it refuses, fails or passes over something."""

from __future__ import annotations

from typing import Final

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
MSG_CACHE_TOOL_NAME: Final = "A cache tool is lowercase words dotted by service, e.g. 'serp.google'; got {tool!r}."
MSG_CACHE_TOOL_TAKEN: Final = "The cache tool {tool!r} is already registered."
MSG_CACHE_TOOL_RESERVED: Final = "The cache tool name {tool!r} is reserved for the cache's own entries."
MSG_CACHE_SCOPE: Final = "A cache scope is text that is not empty, or None for none; got {got}."
MSG_CACHE_QUERY: Final = "A cache key needs a query, as text with more than white space in it."
MSG_CACHE_URL: Final = "An extract key needs one http or https URL with a valid host and port."
MSG_CACHE_KEY_VALUE: Final = "The cache key's {name} must be {kind}; got a value of type {got}."
MSG_CACHE_KEY_DOCUMENT: Final = (
    "A key spec returned a value of type {got} for {name!r}, which a key cannot hold: it takes only text, whole "
    "numbers, true, false, None and lists of text."
)
MSG_CACHE_EXTRACT_FORMAT: Final = "An extract key needs the format the page is returned in, resolved before keying."
MSG_CACHE_UNCACHEABLE: Final = "This call is not cached: {reason}."
MSG_CACHE_UNCACHEABLE_PARAM: Final = "This call is not cached: {reason} {param!r}."
MSG_CACHE_STORE_FAILED: Final = "The cache store failed, and the call went live: %s"
MSG_CACHE_CHECK_FAILED: Final = "A cache check failed, and the call went live: %s"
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
MSG_CACHE_OTHER_VERSION: Final = "Not a cache entry of the version this package reads."
MSG_CACHE_UNREADABLE: Final = "A cache entry could not be read and was treated as a miss: %s"
