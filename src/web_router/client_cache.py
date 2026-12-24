"""``cache=`` on the routers: the cache a router is built with.

Kept apart so ``client.py`` stops growing. A router has no cache unless it is given one: a
:class:`~web_router.cache.CacheStore` (an async one for :class:`~web_router.AsyncWebRouter`), a
:class:`~web_router.cache.Cache`, ``"memory"``, or a file path for a SQLite store. With ``use_environment``
and no ``cache=``, ``WEB_ROUTER_CACHE`` names one the same way, or a Redis URL. An opt-in cache keeps the
text of every query and page it stores, which a router without one never does.

The lookup itself is :mod:`web_router.client_caching`'s. A store built here from a path, a name or the environment is
closed with the router; a store or a cache passed in stays the caller's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final, TypeVar, cast

from web_router._environment import env_value
from web_router.cache.cache import Cache
from web_router.cache.caller import marked
from web_router.cache.opening import opened
from web_router.cache.rules import seconds
from web_router.constants_cache import CACHE_ENV
from web_router.constants_cache_messages import (
    MSG_CACHE_BAD_ARG,
    MSG_CACHE_WANTS_ASYNC,
    MSG_CACHE_WANTS_SYNC,
)
from web_router.exceptions import ConfigurationError
from web_router.exceptions_typed import InvalidParameterError
from web_router.hooks_attempts import policing
from web_router.types_cache_info import CacheInfo

if TYPE_CHECKING:
    from collections.abc import Callable

    from web_router.hooks import PolicyHook
    from web_router.types import ExtractResponse

_ResponseT = TypeVar("_ResponseT")

CacheArg = Any
"""What ``cache=`` takes: a store, a :class:`~web_router.cache.Cache`, ``"memory"``, a file path, or None."""


class _FromEnvironment:
    def __repr__(self) -> str:
        return f"<{CACHE_ENV}>"


FROM_ENVIRONMENT: Final = _FromEnvironment()
"""``cache=``'s default: the cache ``WEB_ROUTER_CACHE`` names, when the router reads the environment; else none."""


class RouterCache:
    """The cache a router was built with, shared by both routers."""

    _cache: Cache | None
    _hooks: tuple[PolicyHook, ...]
    _cache_owned: bool
    _async_cache = False

    @property
    def cache(self) -> Cache | None:
        """The cache this router looks up before it calls a vendor, or None when it has none."""
        return self._cache

    def _policed(self) -> bool:
        """Whether policy hooks check this call, which then neither reads nor writes the cache (:func:`.policing`)."""
        return bool(self._hooks) or policing()

    def _bypassed(self, response: _ResponseT, reason: str) -> _ResponseT:
        """``response``, answered without the cache this router has, saying why; unchanged with no cache."""
        if self._cache is None:
            return response
        return cast("_ResponseT", marked(cast("Any", response), CacheInfo(status="bypass", reason=reason)))

    def _bypassed_pages(self, response: ExtractResponse, reason: str) -> ExtractResponse:
        """An extract answered without the cache this router has, each page saying why."""
        info = CacheInfo(status="bypass", reason=reason)
        return response.model_copy(update={"documents": [marked(page, info) for page in response.documents]})

    def _init_cache(self, cache: CacheArg, then: Callable[[], None]) -> None:
        """Build or take the router's cache, in the router's environment, and finish building the router with ``then``:
        when that fails, a store built here is closed, since the router is never returned to close it."""
        self._take_cache(cache, self._async_cache)
        try:
            then()
        except BaseException:
            self._discard_cache()
            raise

    def _take_cache(self, cache: CacheArg, asynchronous: bool) -> None:
        self._cache, self._cache_owned = None, False
        named = env_value(CACHE_ENV) if cache is FROM_ENVIRONMENT else None
        if cache is FROM_ENVIRONMENT:
            cache = named or None
        if cache is None:
            return
        built = opened(cache, asynchronous, allow_redis=bool(named))
        self._cache_owned = built is not None
        store = built if built is not None else cache
        self._cache = store if isinstance(store, Cache) else Cache(_checked_store(store))
        if self._cache.is_async != asynchronous:
            raise ConfigurationError(_mismatch(type(self).__name__, self._cache.cache_store, asynchronous))

    def _close_cache(self) -> None:
        if self._cache is not None and self._cache_owned:
            self._cache.cache_store.close()

    def _discard_cache(self) -> None:
        """Close a store built here when the router that built it fails to be built: from sync code, either kind."""
        if self._cache is None or not self._cache_owned:
            return
        store = self._cache.cache_store
        closer = getattr(store, "close", None) or getattr(getattr(store, "sync", None), "close", None)
        if closer is not None:  # an async Redis client opens no connection until its first command
            closer()

    async def _aclose_cache(self) -> None:
        if self._cache is not None and self._cache_owned:
            await self._cache.cache_store.aclose()


def checked_max_age(max_age: float | None) -> None:
    """Refuse a ``max_age`` that is not a number of seconds, cache or none, as ``timeout`` is refused."""
    try:
        if max_age is not None:
            seconds(max_age, allow_zero=True)
    except ValueError as exc:
        raise InvalidParameterError("max_age", str(exc)) from None


def _checked_store(store: Any) -> Any:
    if not all(callable(getattr(store, name, None)) for name in ("get_many", "set", "delete")):
        raise ConfigurationError(MSG_CACHE_BAD_ARG.format(value=type(store).__name__))
    return store


def _mismatch(router: str, store: Any, asynchronous: bool) -> str:
    message = MSG_CACHE_WANTS_ASYNC if asynchronous else MSG_CACHE_WANTS_SYNC
    return message.format(router=router, store=type(store).__name__)
