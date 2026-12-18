"""Shared pieces for the limits tests: a hand-moved clock, principals and a provider that counts calls."""

from __future__ import annotations

import asyncio

import pytest

from web_router_gateway.auth import Plane, Principal
from web_router_gateway.config.schema_limits import Limit, Limits
from web_router_gateway.limits import Admission, LimitPolicy, LocalPermitStore


class Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Provider:
    """Stands in for provider work: counts calls, the most at once, and can hold each call open."""

    def __init__(self) -> None:
        self.calls = 0
        self.running = 0
        self.peak = 0
        self.gate = asyncio.Event()
        self.gate.set()

    async def __call__(self) -> None:
        self.calls += 1
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await self.gate.wait()
        finally:
            self.running -= 1


def principal(kid: str = "kid000000001", team: str | None = "research") -> Principal:
    return Principal(Plane.DATA, kid, team, None, None, frozenset())


def admission(
    store: LocalPermitStore, key: Limit = Limit(), team: Limit = Limit(), wait: float = 0.0, **teams: Limit
) -> Admission:
    return Admission(store, LimitPolicy(Limits(key=key, team=team), teams), wait=wait)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(clock: Clock) -> LocalPermitStore:
    return LocalPermitStore(clock=clock)


@pytest.fixture
def provider() -> Provider:
    return Provider()
