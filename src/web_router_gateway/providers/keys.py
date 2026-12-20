"""What a call asks the pool for, and the key of one pooled router."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar

from web_router_gateway.constants_providers import PROFILE_AUTO

R = TypeVar("R")


class Resolved(Protocol):
    """What the pool needs from a resolved credential set: a fingerprint that changes when a secret does."""

    @property
    def fingerprint(self) -> str: ...


@dataclass(frozen=True)
class Route:
    """What a call asks the pool for: a credential set, and the lane, profile and preference it runs under."""

    set_id: str
    lane: str | None = None
    profile: str = PROFILE_AUTO
    preference: str | None = None


@dataclass(frozen=True)
class PoolKey(Route):
    """A :class:`Route` at one version of its credential set: one pooled router."""

    version: int = 0


@dataclass
class PoolEntry(Generic[R]):
    """A pooled router, the leases holding it, whether it is retired, and when it was last leased."""

    router: R
    leases: int = 0
    retired: bool = False
    used: int = 0
