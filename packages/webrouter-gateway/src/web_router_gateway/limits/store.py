"""What a permit counts against, and the permit a store hands out for it.

A store counts a permit's slot only once it is granted, so a caller cancelled or timed out while
waiting holds nothing, and gives each slot back exactly once, however many times it is released.
A call counts toward a rate only once it starts, after every slot it needs is held.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Scope:
    """What a permit counts against: ``kind`` is ``key``, ``team`` or ``lane``, ``name`` its kid or id."""

    kind: str
    name: str

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.name}"


@dataclass(eq=False)
class Permit:
    """One granted concurrency slot in ``scope``; ``rpm`` is the rate its call counts toward once started."""

    scope: Scope
    rpm: int | None
    released: bool = False
