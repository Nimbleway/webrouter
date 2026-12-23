"""The cache's two errors: a call it will not key, and an entry a store will not keep.

Kept out of :mod:`web_router.exceptions`, as :mod:`web_router.exceptions_vendors` is; it imports that, never the
reverse.
"""

from __future__ import annotations

from web_router.constants_cache_messages import (
    MSG_CACHE_TOO_LARGE,
    MSG_CACHE_UNCACHEABLE,
    MSG_CACHE_UNCACHEABLE_PARAM,
)
from web_router.exceptions import WebRouterError


class CacheEntryTooLargeError(WebRouterError):
    """A store refused an entry too large for it; nothing was written, and what the key held is still there.

    The entry is over the store's ``max_entry_bytes`` or more than its ``max_bytes`` can hold, both compressed, or
    over :data:`~web_router.constants_cache.CACHE_MAX_EXPANDED_BYTES` before compression. ``size`` and ``limit``
    are the two numbers compared.

    ``set()`` returns nothing, so this is how the caller learns why: the call still returns its response, and
    its ``cache`` block reports ``bypass`` with reason ``too_large``.
    """

    def __init__(self, size: int, limit: int) -> None:
        self.size = size
        self.limit = limit
        super().__init__(MSG_CACHE_TOO_LARGE.format(size=size, limit=limit))


class UncacheableCallError(WebRouterError):
    """A call the cache will neither look up nor store; ``reason`` says why, as the ``cache`` block reports it.

    ``param`` names the param when the reason is one the key spec does not know.
    """

    def __init__(self, reason: str, *, param: str | None = None) -> None:
        self.reason = reason
        self.param = param
        message = MSG_CACHE_UNCACHEABLE_PARAM if param else MSG_CACHE_UNCACHEABLE
        super().__init__(message.format(reason=reason, param=param))
