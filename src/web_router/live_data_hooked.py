"""A ``live_data`` run under the attempt hooks in force (:mod:`web_router.routing.attempt_hooks`).

A live data run has no ``auto`` chain to hook, so with a hook in force it runs as
a call to its one backend: admitted before it is sent, held to the shared budgets
in force, and reported when it ends, at its list price. With no hook in force, or
inside a call that already sent it (the MCP server charges ``live_data`` itself),
it runs as it always has; an event sink in force (:mod:`web_router.governance.events`) only hears of it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import Any, cast

from web_router.governance.events import call_events, settled
from web_router.providers.base import LiveDataProvider
from web_router.routing.attempt_hooks import hooked
from web_router.routing.attempts import Attempt
from web_router.routing.budget import budget_scope
from web_router.routing.budget_hooks import LEDGERS
from web_router.routing.contract import ToolName
from web_router.types_live_data import LiveDataRequest, LiveDataResponse

_LIVE_DATA = cast("ToolName", "live_data")
"""The method a live data attempt is checked and priced as: the price list's ``live_data``."""


def _held(router: Any, backend: LiveDataProvider, request: LiveDataRequest) -> AbstractContextManager[Any]:
    if _holding(backend.name):
        return nullcontext()
    if not hooked():
        return _heard(backend, request)
    return budget_scope(None, _LIVE_DATA, backend, request, router)


@contextmanager
def _heard(backend: LiveDataProvider, request: LiveDataRequest) -> Iterator[None]:
    """The run, told to the event sinks but held to no budget: listening must not change what a run is charged."""
    with call_events(_LIVE_DATA):
        settled(Attempt(tool=_LIVE_DATA, provider=backend.name, request=request), True)
        yield


def _holding(name: str) -> bool:
    """Whether the innermost call in force already sent this run itself; one made inside another call's attempt
    is checked as any nested call is."""
    held = LEDGERS.get()
    return bool(held) and any(
        one.own and one.attempt.tool == _LIVE_DATA and one.provider == name for one in held[-1].tried
    )


def run(router: Any, backend: LiveDataProvider, request: LiveDataRequest) -> LiveDataResponse:
    """``backend``'s run of ``request`` for ``router``, under the hooks in force."""
    with _held(router, backend, request):
        return backend.run(request)


async def arun(router: Any, backend: LiveDataProvider, request: LiveDataRequest) -> LiveDataResponse:
    """As :func:`run`, awaited."""
    with _held(router, backend, request):
        return await backend.arun(request)
