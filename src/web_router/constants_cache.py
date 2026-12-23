"""The response cache's defaults and messages: what :mod:`web_router.cache` reads by name.

Kept apart so :mod:`web_router.constants` stops growing. It imports nothing of ours.
"""

from __future__ import annotations

import re
from typing import Final

REDIS_REQUIREMENT: Final = "redis>=5.0.1"
"""What a caller installs beside the wheel for :class:`~web_router.cache.RedisCacheStore`. No extra declares it:
the wheel depends on no server package. 5.0.0's asyncio client has no ``aclose()``."""

CACHE_DEFAULT_MAX_AGE_S: Final = 86_400.0
"""The oldest response a cache serves when nothing asks for fresher: 24 hours, for every tool."""

CACHE_CEILING_S: Final = 86_400.0
"""The longest any entry is kept, and the time to live it is written with: no call is served anything older."""

CACHE_ENV: Final = "WEB_ROUTER_CACHE"
"""Turns a router's cache on when it is built without ``cache=``: a file path, ``memory``, or a Redis URL."""

CACHE_ENV_MEMORY: Final = "memory"
CACHE_REDIS_SCHEMES: Final = ("redis://", "rediss://")
"""The URL schemes ``WEB_ROUTER_CACHE`` reads as a Redis server rather than a file path."""

CACHE_REASON_TOO_LARGE: Final = "too_large"
CACHE_REASON_STORE_ERROR: Final = "store_error"
CACHE_REASON_MAX_AGE_0: Final = "max_age_0"
CACHE_REASON_GOVERNANCE: Final = "governance"
CACHE_REASON_UNKEYABLE: Final = "unkeyable"
CACHE_REASON_UNMATCHED: Final = "unmatched"
"""A live page the vendor returned under a URL that cannot be told to be one asked for: returned, never stored."""
CACHE_PROVIDER: Final = "cache"
"""The ``provider`` of an extract whose every page the cache served; each page's ``cache.vendor`` names its vendor."""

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

CACHE_KEY_VERSION: Final = 1
"""The key spec's version, hashed into every key: a change to what a key holds moves it, so no old entry matches."""

CACHE_TOOL_NAME: Final = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*")
"""What a registered tool may be called: lowercase words, dotted by service, e.g. ``serp.google``."""

CACHE_DEFAULT_SEARCH_INDEX: Final = "general"
"""The index a search with none is keyed under: the general web."""

SEARCH_KEYED: Final = frozenset(
    {
        "query",
        "search_depth",
        "index",
        "include_domains",
        "exclude_domains",
        "recency",
        "country",
        "locale",
        "safe_search",
        "effort",
        "mode",
    }
)
"""A search's params that change its response, so its key holds them."""

SEARCH_UNKEYED: Final = frozenset(
    {
        "max_results",
        "provider",
        "provider_options",
        "timeout",
        "max_age",
        "budget",
        "data_apis",
        "data_apis_only",
        "configured_only",
    }
)
"""A search's params its key leaves out: how many results, which vendor responds, how long to wait or pay."""

ANSWER_KEYED: Final = frozenset(
    {"query", "include_domains", "exclude_domains", "recency", "country", "locale", "safe_search", "mode"}
)
"""An answer's params that change its response, so its key holds them."""

ANSWER_UNKEYED: Final = frozenset({"provider", "provider_options", "timeout", "max_age", "budget"})
"""An answer's params its key leaves out: which vendor responds, and how long to wait or pay."""

EXTRACT_KEYED: Final = frozenset({"url", "format", "mode"})
"""One page's params that change its response."""

EXTRACT_UNKEYED: Final = frozenset(
    {"provider", "provider_options", "profile", "timeout", "max_age", "budget", "data_apis", "configured_only"}
)
"""One page's params its key leaves out."""

CACHE_URL_SCHEMES: Final = {"http": 80, "https": 443}
"""The schemes a page is keyed for, each with the port it implies: dropped from a key, so ``:443`` and none match."""

CACHE_WHITESPACE: Final = re.compile("[\t\n\v\f\r \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+")
"""Unicode's White_Space characters, which separate a query's words: spelled out, since each language's ``\\s``
and ``split()`` differ (Python's adds U+001C to U+001F; none of them is white space here, nor is U+FEFF)."""

CACHE_URL_REMOVED: Final = re.compile("[\t\n\r]")
"""Removed anywhere in a URL before it is read, as a browser's address bar removes them."""

CACHE_URL_PARTS: Final = re.compile(
    r"(?P<scheme>[^:/?#]+)://(?:(?P<userinfo>[^/?#]*)@)?(?P<host>\[[^\[\]@/?#]*\]|[^\[\]:@/?#\\]*)(?::(?P<port>[0-9]*))?"
    r"(?P<path>/[^?#]*)?(?:\?(?P<query>[^#]*))?(?:#(?P<fragment>.*))?"
)
"""A URL split as the key spec's page splits one. Not ``urlsplit()``, whose answer changes between Python releases:
3.11.0 reads the port ``+80``, 3.11.3 any text in brackets, and every one refuses a host NFKC would rewrite."""

CACHE_URL_MAX_PORT: Final = 65535

CACHE_URL_ROUTE: Final = ("/", "!")
"""How a fragment that names a page starts, ``#/pricing`` or ``#!pricing``: a key keeps it, and drops any other."""

CACHE_URL_EDGE: Final = "".join(chr(code) for code in range(0x21))
"""Trimmed from both ends of a URL, a domain, a country or a locale: the C0 controls and the space."""

CACHE_BYPASS_TOOL: Final = "tool"
CACHE_BYPASS_PROFILE: Final = "profile"
CACHE_BYPASS_PROVIDER_OPTIONS: Final = "provider_options"
CACHE_BYPASS_DATA_APIS_ONLY: Final = "data_apis_only"
CACHE_BYPASS_UNKEYED: Final = "unkeyed_param"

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
CACHE_ARG_SHOWN: Final = "cache="
"""How an error names the argument, where the environment did not name the cache."""
MSG_CACHE_BAD_URL: Final = (
    "A cache is named by a file path, 'memory' or a redis:// or rediss:// URL, not by another URL."
)
"""Shows none of the URL, which may hold a password."""
MSG_CACHE_REDIS_URL: Final = "cache= takes no Redis URL: pass cache={store}(url) instead."
"""Names no variable, so a router that reads no environment adds no hint about one."""
CACHE_REASON_RULE_ERROR: Final = "max_age_rule"
MSG_CACHE_BAD_ARG: Final = (
    "cache= takes a CacheStore, an AsyncCacheStore, a Cache, a file path or 'memory', got {value!r}."
)
MSG_CACHE_OTHER_VERSION: Final = "Not a cache entry of the version this package reads."
MSG_CACHE_UNREADABLE: Final = "A cache entry could not be read and was treated as a miss: %s"
