"""A network router with a price: its decision is held on the call's budget before the decider is asked.

The Gateway builds every network router that declares a ``decision_cost_usd`` above zero inside :class:`Priced`,
under the name :data:`PRICED_ROUTER`, so the library builds and closes it like any router named in a profile.
Each time the router is asked, the call's ``decide`` (set by :func:`deciding`) holds the price first, apart
from the holds of the vendor attempts. With no call in force, or a hold the budget refuses, the decider is not
asked: the router fails, and the call runs on the library's own order instead, which sends nothing to a decider.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final

from web_router.constants_invoke import (
    ROUTER_COST_ATTR,
    ROUTER_EXTRA_MODES_ATTR,
    ROUTER_MEASURED_COSTS_ATTR,
    ROUTER_NAME_ATTR,
    ROUTER_ROUTE_MODES_ATTR,
    ROUTER_ROUTE_TOOLS_ATTR,
    ROUTER_TIMEOUT_ATTR,
    ROUTER_URL_POLICY_ATTR,
)
from web_router.routing.contract import RouteRequest
from web_router.routing.registry import aclose_router, discard_router, register_router, resolve_router
from web_router_gateway.constants import MSG_DECISION_NOT_HELD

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

Decide = Callable[[float], bool]
"""Holds a decision's price in US dollars on the running call; ``False`` when the budget refuses it. Blocks."""

_DECIDE: ContextVar[Decide | None] = ContextVar("gateway_decide", default=None)


class DecisionNotHeldError(Exception):
    """The decider was not asked: no call holds its price."""


class Priced:
    """``inner``, asked only once the running call holds ``decision_cost_usd`` for it."""

    def __init__(self, inner: Any, decision_cost_usd: float) -> None:
        self._inner, self._price = inner, decision_cost_usd
        for name in _SHOWN:
            if (value := getattr(inner, name, None)) is not None:
                setattr(self, name, value)
        setattr(self, ROUTER_COST_ATTR, decision_cost_usd)  # the library adds it to the call's estimate

    async def aroute(self, req: RouteRequest) -> Any:
        """``inner``'s decision, its price held first.

        Raises:
            DecisionNotHeldError: no call is in force, or its budget refused the price; nothing was sent.
        """
        decide = _DECIDE.get()
        if decide is None or not await asyncio.to_thread(decide, self._price):
            raise DecisionNotHeldError(MSG_DECISION_NOT_HELD)
        if callable(getattr(self._inner, "aroute", None)):
            return await self._inner.aroute(req)
        return await asyncio.to_thread(self._inner.route, req)

    def close(self) -> None:
        discard_router(self._inner)

    async def aclose(self) -> None:
        await aclose_router(self._inner)


def _priced(*, inner: str, decision_cost_usd: float, inner_config: dict[str, Any] | None = None) -> Priced:
    built = resolve_router(inner, inner_config)[1]
    return Priced(built, decision_cost_usd)


register_router(PRICED_ROUTER, _priced)


@contextmanager
def deciding(decide: Decide) -> Iterator[None]:
    """Hold each decision a priced router makes in the block with ``decide``."""
    token = _DECIDE.set(decide)
    try:
        yield
    finally:
        _DECIDE.reset(token)
