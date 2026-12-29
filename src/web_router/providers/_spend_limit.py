"""What a browser session opened here may spend: set where a cost cap holds the open, read by its backend.

Held in a context variable, as the per-call deadline is. A cost cap reserves
a session's price before it opens (:func:`web_router.mcp.budget.browser_charged`).
A vendor that bills by use on top of the minutes would spend past what was
reserved, so a backend whose vendor ends a session at a spend limit reads
:func:`spend_limit` and sends it. Outside a cost cap nothing is set, and
nothing is sent.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType

_LIMITS: ContextVar[Mapping[str, float]] = ContextVar("web_router_session_spend_limits", default=MappingProxyType({}))
"""US dollars by backend name: what a session each one opens in this context may spend."""


@contextmanager
def spend_limits(limits: Mapping[str, float]) -> Iterator[None]:
    """Hold the sessions opened inside the block to ``limits``: US dollars by the name of the backend that opens one."""
    token = _LIMITS.set(MappingProxyType(dict(limits)))
    try:
        yield
    finally:
        _LIMITS.reset(token)


def spend_limit(backend: str) -> float | None:
    """The US dollars a session ``backend`` opens here may spend, or ``None`` when no cost cap holds it."""
    return _LIMITS.get().get(backend)
