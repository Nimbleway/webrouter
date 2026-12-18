"""The permit interface every counter store offers: this process's memory now, a shared store later.

A store hands out a :class:`Permit` per scope or raises :class:`LimitError`. It must count a permit
only once it is granted, so a caller cancelled or timed out while waiting holds nothing, and it must
take each permit back exactly once, however many times :meth:`Permit.release` is called. A permit
given back with :meth:`Permit.refund` was never used, so it no longer counts toward the rate either.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from web_router_gateway.config.schema_limits import Limit


@dataclass(frozen=True)
class Scope:
    """What a permit counts against: ``kind`` is ``key`` or ``team``, ``name`` its kid or team id."""

    kind: str
    name: str

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.name}"


class Permit:
    """One granted slot; :meth:`release` or :meth:`refund` gives it back the first time, then nothing."""

    def __init__(self, scope: Scope, give_back: Callable[[bool], Awaitable[None]]) -> None:
        self.scope = scope
        self._give_back = give_back
        self._released = False

    @property
    def released(self) -> bool:
        return self._released

    async def release(self) -> None:
        """Give the slot back after the call ran; its start still counts toward the rate."""
        await self._return(refund=False)

    async def refund(self) -> None:
        """Give the slot back for a call that never started; its start no longer counts."""
        await self._return(refund=True)

    async def _return(self, *, refund: bool) -> None:
        if self._released:
            return
        self._released = True
        await self._give_back(refund)


class PermitStore(Protocol):
    async def acquire(self, scope: Scope, limit: Limit, wait: float) -> Permit:
        """A permit for ``scope``, waiting up to ``wait`` seconds for a concurrency slot.

        Raises:
            LimitError: the scope is at its rate limit, or no slot came free in time.
        """
        ...
