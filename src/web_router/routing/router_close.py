"""Closing a router that web-router built by name, from sync or async code."""

from __future__ import annotations

import inspect

from web_router.routing._runner import _on_private_loop


def close_router(router: object) -> None:
    """Call an owned router's ``close()``, when it has one."""
    close = getattr(router, "close", None)
    if callable(close):
        close()


def discard_router(router: object) -> None:
    """Close a router built here from sync code: its ``close()``, else its ``aclose()``, awaited before this returns.

    An ``aclose()`` runs on web-router's private loop, where a sync caller's async router ran its calls, so it
    is finished -- or its error raised -- whether or not this thread has a loop running.
    """
    if callable(getattr(router, "close", None)):
        close_router(router)
        return
    aclose = getattr(router, "aclose", None)
    result = aclose() if callable(aclose) else None
    if inspect.isawaitable(result):
        _on_private_loop(result).result()


async def aclose_router(router: object) -> None:
    """Await an owned router's ``aclose()``, else call its ``close()``, when it has either."""
    aclose = getattr(router, "aclose", None)
    if callable(aclose):
        result = aclose()
        if inspect.isawaitable(result):
            await result
        return
    close_router(router)
