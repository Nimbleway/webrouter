"""The cache's two errors: a call it will not key, and an entry a store will not keep.

Kept out of :mod:`web_router.exceptions`, as :mod:`web_router.exceptions_vendors` is; it imports that, never the
reverse.
"""

from __future__ import annotations

from web_router.constants_cache import MSG_CACHE_TOO_LARGE, MSG_CACHE_UNCACHEABLE, MSG_CACHE_UNCACHEABLE_PARAMETER
from web_router.exceptions import WebRouterError


class CacheEntryTooLargeError(WebRouterError):
    """A store refused an entry over its ``max_entry_bytes``; nothing was written.

    ``set()`` returns nothing, so this is how the caller learns why: the call still returns its response, and
    its ``cache`` block reports ``bypass`` with reason ``too_large``.
    """

    def __init__(self, size: int, limit: int) -> None:
        self.size = size
        self.limit = limit
        super().__init__(MSG_CACHE_TOO_LARGE.format(size=size, limit=limit))


class UncacheableCallError(WebRouterError):
    """A call the cache will neither look up nor store; ``reason`` says why, as the ``cache`` block reports it.

    ``parameter`` names the argument when the reason is one the key spec does not know.
    """

    def __init__(self, reason: str, *, parameter: str | None = None) -> None:
        self.reason = reason
        self.parameter = parameter
        message = MSG_CACHE_UNCACHEABLE_PARAMETER if parameter else MSG_CACHE_UNCACHEABLE
        super().__init__(message.format(reason=reason, parameter=parameter))
