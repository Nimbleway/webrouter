"""A network router with a price: its decision is held on the call's budget before the decider is asked.

The Gateway builds every network router that declares a ``decision_cost_usd`` above zero inside :class:`Priced`,
under the name :data:`PRICED_ROUTER`, so the library builds and closes it like any router named in a profile.
Each time the router is asked, the call's ``decide`` (set by :func:`deciding`) holds the price first, apart
from the holds of the vendor attempts. With no call in force, or a hold the budget refuses, the decider is not
asked: the router fails, and the call runs on the library's own order instead, which sends nothing to a decider.
A ``fallback`` member that fails this way is passed over, and the next member is asked, its own price held first.
Writing the hold does not use up the decider's own time: the router has :data:`HOLD_WAIT_S` more for it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import Any, Final

from web_router.constants_invoke import (
    ROUTER_EXTRA_MODES_ATTR,
    ROUTER_MEASURED_COSTS_ATTR,
    ROUTER_NAME_ATTR,
    ROUTER_ROUTE_MODES_ATTR,
    ROUTER_ROUTE_TOOLS_ATTR,
    ROUTER_TIMEOUT_ATTR,
    ROUTER_TIMEOUT_S,
    ROUTER_URL_POLICY_ATTR,
)
from web_router.routing.contract import RouteRequest
from web_router.routing.registry import aclose_router, discard_router, register_router, resolve_router
from web_router_gateway.constants import HOLD_WAIT_S, LOG_HOLD_TOO_SLOW, MSG_DECISION_NOT_HELD
from web_router_gateway.routing.own_thread import on_own_thread

log = logging.getLogger(__name__)

PRICED_ROUTER: Final = "gateway-priced"
_SHOWN = (
    ROUTER_TIMEOUT_ATTR,
    ROUTER_ROUTE_TOOLS_ATTR,
    ROUTER_ROUTE_MODES_ATTR,
    ROUTER_EXTRA_MODES_ATTR,
    ROUTER_MEASURED_COSTS_ATTR,
    ROUTER_URL_POLICY_ATTR,
    ROUTER_NAME_ATTR,
)
"""What the library reads from a router, shown as the wrapped router declares it."""

Decide = Callable[[float], Callable[[], None] | None]
"""Holds a decision's price in US dollars on the running call. Blocks.

It returns what marks the decision asked, which then makes it charged, or ``None`` when the budget refuses it.
"""

_DECIDE: ContextVar[Decide | None] = ContextVar("gateway_decide", default=None)


class DecisionNotHeldError(Exception):
    """The decider was not asked: no call holds its price."""


class Priced:
    """``inner``, asked only once the running call holds ``decision_cost_usd`` for it, and named as ``inner`` is."""

    def __init__(self, inner: Any, decision_cost_usd: float, name: str | None = None) -> None:
        self._inner, self._price = inner, decision_cost_usd
        self.router_name = name
        for shown in _SHOWN:
            if (value := getattr(inner, shown, None)) is not None:
                setattr(self, shown, value)
        self._limit: Any = ROUTER_TIMEOUT_S if (limit := getattr(inner, ROUTER_TIMEOUT_ATTR, None)) is None else limit
        if isinstance(self._limit, int | float) and not isinstance(self._limit, bool) and self._limit > 0:
            self.timeout_s = self._limit + HOLD_WAIT_S  # a limit the library refuses stays shown, as declared

    async def aroute(self, req: RouteRequest) -> Any:
        """``inner``'s decision, its price held first.

        ``inner`` is given its own time limit, or the time left once the hold is written when that is less.

        Raises:
            DecisionNotHeldError: no call is in force, its budget refused the price, or writing the hold used up
                the router's time; nothing was sent.
        """
        decide, started = _DECIDE.get(), time.perf_counter()
        asked = None if decide is None else await asyncio.to_thread(decide, self._price)
        if asked is None:
            raise DecisionNotHeldError(MSG_DECISION_NOT_HELD)
        if (left := req.deadline_s - (time.perf_counter() - started)) <= 0:
            log.warning(LOG_HOLD_TOO_SLOW)
            raise DecisionNotHeldError(MSG_DECISION_NOT_HELD)  # its hold, left unmarked, is given back
        asked()  # a hold this call stopped waiting for stays unmarked, and is given back
        req = replace(req, deadline_s=min(left, self._limit))
        if callable(aroute := getattr(self._inner, "aroute", None)):
            return await aroute(req)
        # a router can be a plain function; a coroutine one's answer is awaited by the library
        return await on_own_thread(getattr(self._inner, "route", self._inner), req)

    def close(self) -> None:
        discard_router(self._inner)

    async def aclose(self) -> None:
        await aclose_router(self._inner)


def _priced(*, inner: str, decision_cost_usd: float, inner_config: dict[str, Any] | None = None) -> Priced:
    built = resolve_router(inner, inner_config)[1]
    return Priced(built, decision_cost_usd, inner.strip())


register_router(PRICED_ROUTER, _priced)


@contextmanager
def deciding(decide: Decide) -> Iterator[None]:
    """Hold each decision a priced router makes in the block with ``decide``."""
    token = _DECIDE.set(decide)
    try:
        yield
    finally:
        _DECIDE.reset(token)
