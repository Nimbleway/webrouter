"""The store ``cache="memory"``, a file path or ``WEB_ROUTER_CACHE`` names, opened for a router."""

from __future__ import annotations

import os
from typing import Any

from web_router.constants_cache import CACHE_ARG_SHOWN, CACHE_ENV, CACHE_ENV_MEMORY, CACHE_REDIS_SCHEMES
from web_router.constants_cache_messages import MSG_CACHE_BAD_URL, MSG_CACHE_NOT_OPENED, MSG_CACHE_REDIS_URL
from web_router.exceptions import ConfigurationError


def opened(cache: Any, asynchronous: bool, *, allow_redis: bool) -> Any:
    """:func:`_store_named`'s store; one that cannot be opened (no such folder, not a database, a bad URL) is refused.

    A name that is a URL may hold a password, and the error it raised may quote it: only the error's type is shown.
    """
    import sqlite3

    try:
        return _store_named(cache, asynchronous, allow_redis=allow_redis)
    except (OSError, ValueError, sqlite3.Error) as exc:
        url = "://" in str(cache)
        error = type(exc).__name__ if url else f"{type(exc).__name__}: {exc}"
        source = CACHE_ENV if allow_redis else CACHE_ARG_SHOWN
        raise ConfigurationError(MSG_CACHE_NOT_OPENED.format(source=source, error=error)) from (None if url else exc)


def _store_named(cache: Any, asynchronous: bool, *, allow_redis: bool) -> Any:
    """The store a name builds -- ``"memory"``, a file path, or from the environment a Redis URL -- else None."""
    if not isinstance(cache, str | os.PathLike):
        return None
    from web_router.cache import (
        AsyncMemoryCacheStore,
        AsyncRedisCacheStore,
        AsyncSqliteCacheStore,
        MemoryCacheStore,
        RedisCacheStore,
        SqliteCacheStore,
    )

    text = os.fsdecode(cache)  # a path-like may hold bytes
    one_slash = tuple(url.removesuffix("//") for url in CACHE_REDIS_SCHEMES)
    scheme, separator, rest = text.strip().partition("://")
    if separator:  # a URL, never a path: as one it would make a folder named after the URL, password and all
        text = f"{scheme.lower()}://{rest}"
    if text == CACHE_ENV_MEMORY:
        return AsyncMemoryCacheStore() if asynchronous else MemoryCacheStore()
    if text.startswith(CACHE_REDIS_SCHEMES):
        store = AsyncRedisCacheStore if asynchronous else RedisCacheStore
        if not allow_redis:
            raise ConfigurationError(MSG_CACHE_REDIS_URL.format(store=store.__name__))
        return store(text)
    if separator or scheme.lower().startswith(one_slash):  # what pathlib makes of a Redis URL
        raise ConfigurationError(MSG_CACHE_BAD_URL)
    return AsyncSqliteCacheStore(text) if asynchronous else SqliteCacheStore(text)
