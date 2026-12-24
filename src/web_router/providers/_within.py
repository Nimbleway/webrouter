"""Holding an async call to its deadline from outside: the call is cancelled when the deadline arrives.

Apart from :mod:`._deadline`, which raises what the cut amounts to.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TYPE_CHECKING, TypeVar

from web_router.providers._in_flight import in_flight

if TYPE_CHECKING:
    from web_router.providers._deadline import Deadline

_ResultT = TypeVar("_ResultT")


class _DeadlineReached(Exception):
    """:func:`_within`'s own signal that the deadline cut a call off, apart from any timeout the call raised itself."""


async def _within(deadline: Deadline, awaitable: Awaitable[_ResultT]) -> _ResultT:
    """Await ``awaitable``, cancelling it when ``deadline`` arrives.

    The transports clamp every request to the time left as well, but a call
    can make several requests, or sleep between them; this is what holds an
    async call to the deadline whatever it does inside. A call cut off while
    it holds an empty answer returns that answer.

    Raises:
        _DeadlineReached: the deadline arrived first and no answer was held,
            with the cancellation's ``TimeoutError`` as its cause.
    """
    try:
        return await asyncio.wait_for(awaitable, timeout=max(0.0, deadline.left()))
    except TimeoutError as exc:
        flight = in_flight()
        report = None if flight is None else flight.cut_off
        # wait_for's own timeout and one the call raised itself are the same
        # class. A walk that was cancelled proves it is wait_for's, even when
        # its timer fired a clock tick early; otherwise only the clock tells.
        if report is None and deadline.left() > 0:
            raise
        if report is not None:
            report()
        if flight is not None and flight.held is not None:
            return flight.held  # type: ignore[no-any-return]
        raise _DeadlineReached from exc
