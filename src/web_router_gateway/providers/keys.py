"""What a call asks the pool for, and the key of one pooled router."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from web_router_gateway.constants_providers import PROFILE_AUTO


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
