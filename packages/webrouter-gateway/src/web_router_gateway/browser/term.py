"""How long one browser session may still live: to the end of the minutes held, which are extended as it goes on."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from web_router_gateway.browser import constants as c
from web_router_gateway.browser.meter import Meter
from web_router_gateway.execution.errors import ExecutionError
from web_router_gateway.execution.grants import Grant

log = logging.getLogger(__name__)


class Term:
    """The time of the session ``meter`` pays for, counted from just before its first hold is taken."""

    def __init__(self, meter: Meter, grant: Grant, clock: Callable[[], float]) -> None:
        self._meter, self._grant, self._clock = meter, grant, clock
        self._began = clock()
        self._refused = False
        """Whether the next minutes were refused, the last time they were asked for."""
        self._ask_from = 0.0
        self._asking: asyncio.Task[None] | None = None

    def left(self) -> float:
        """Seconds until the minutes held run out, which ends the session."""
        return self._until(self._meter.held)

    def seconds_left(self) -> int:
        """How long the session may still live at most, given the budget: an idle one is closed sooner."""
        return max(int(self._until(self._meter.held if self._refused else self._meter.longest)), 0)

    def warning(self) -> str | None:
        """What to tell the agent of a session that ends early because no more minutes could be held."""
        return c.MSG_NOT_EXTENDED.format(seconds=self.seconds_left()) if self._refused else None

    def extend(self) -> None:
        """Start to hold the next minutes when those held are about to run out, again and again while it is refused.

        It does not wait for the store, so one that hangs cannot keep the session open past the minutes held.
        """
        due = self._meter.held < self._meter.longest and self.left() <= c.EXTEND_SECONDS
        if due and self._clock() >= self._ask_from and (self._asking is None or self._asking.done()):
            self._asking = asyncio.create_task(self._ask())

    async def stopped(self) -> None:
        """Wait for a hold being taken, so that it is settled with the others. For the end of the session."""
        if self._asking is not None:
            await asyncio.wait({self._asking})

    async def _ask(self) -> None:
        try:
            await asyncio.to_thread(self._meter.reserve, self._grant)
            self._refused = False
        except ExecutionError as error:
            if not self._refused:
                log.info(c.LOG_NOT_EXTENDED, error.code, self.left())
            self._refused, self._ask_from = True, self._clock() + c.EXTEND_RETRY_SECONDS

    def _until(self, minutes: int) -> float:
        return self._began + minutes * c.SECONDS_PER_MINUTE - self._clock()
