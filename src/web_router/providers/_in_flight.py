"""What an async ``auto`` call had tried when its deadline cut it off: the member in flight, and those that failed.

An async search or answer is cancelled at its deadline from outside (``asyncio.wait_for``),
so ``auto``'s own loop never reaches the handler that names each member's
reason. Each hop notes itself here instead, and the deadline error raised for
the cut-off call reads it, so ``tried`` names the member in flight as the sync
path does. The first empty answer is held here too: the cut-off call returns it
rather than raise, as the sync path does.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from web_router.exceptions import DeadlineExceededError


def members_deadline_error(provider: str, seconds: float, tried: Mapping[str, BaseException]) -> DeadlineExceededError:
    """A chain's deadline naming each member it tried; their errors stay on ``tried_errors`` for the MCP server."""
    error = DeadlineExceededError(provider, seconds, tried="; ".join(f"{n}: {e}" for n, e in tried.items()) or None)
    error.tried_errors = dict(tried)
    return error


@dataclass
class InFlight:
    """One call's hops so far: the member running now, and each one that failed before it."""

    member: str | None = None
    failures: dict[str, BaseException] = field(default_factory=dict)
    held: Any = None
    """The first empty answer of a search or answer walk: what the call returns when the deadline cuts it off."""
    cut_off: Callable[[], None] | None = None
    """Reports the attempt a cancellation ended as cut off: called only when the deadline did the cancelling."""

    def tried(self, seconds: float) -> dict[str, BaseException]:
        """Each member's error, the one in flight last as cut off at the deadline; empty when nothing ran."""
        errors = dict(self.failures)
        if self.member is not None:
            errors[self.member] = DeadlineExceededError(self.member, seconds)
        return errors


_IN_FLIGHT: ContextVar[InFlight | None] = ContextVar("web_router_in_flight", default=None)


@contextmanager
def tracking() -> Iterator[InFlight]:
    """Note the hops made inside the block on a fresh :class:`InFlight`."""
    flight = InFlight()
    token = _IN_FLIGHT.set(flight)
    try:
        yield flight
    finally:
        _IN_FLIGHT.reset(token)


def in_flight() -> InFlight | None:
    """The hops of the call in flight, or ``None`` outside a tracked call."""
    return _IN_FLIGHT.get()
