"""What a permit counts against, and the permit a store hands out for it.

A store counts a permit only once it is granted, so a caller cancelled or timed out while waiting
holds nothing, and takes each permit back exactly once, however many times :meth:`Permit.release`
is called. A permit given back with :meth:`Permit.refund` was never used, so it no longer counts
toward the rate either.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass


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

    def __init__(
        self, scope: Scope, give_back: Callable[[bool], Awaitable[None]], restart: Callable[[], None] = lambda: None
    ) -> None:
        self.scope = scope
        self._give_back = give_back
        self._restart = restart
        self._released = False

    def start(self) -> None:
        """The call starts now: its start in the rate window moves to this moment.

        Raises:
            LimitError: the start granted earlier left the window while the call waited, and the
                rate filled since.
        """
        self._restart()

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
