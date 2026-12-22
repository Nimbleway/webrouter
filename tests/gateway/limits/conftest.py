"""Shared pieces for the limits tests: stores, admissions and a provider that counts calls."""

from __future__ import annotations

import asyncio

import pytest

from tests.gateway.auth.conftest import Clock
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.config.schema_limits import Limit, Limits
from web_router_gateway.limits import Admission, LimitError, LimitPolicy, LocalPermitStore, Permit, Scope

__all__ = ["Clock"]


def principal(kid: str = "kid000000001", team: str | None = "research") -> Principal:
    """A data-plane caller, as authentication would hand it on."""
    return Principal(Plane.DATA, kid, team, None, None, frozenset())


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


async def take(store: LocalPermitStore, scope: Scope, limit: Limit, wait: float = 0.0) -> Permit:
    """A permit whose call has started, as admission hands it on; a refused start holds nothing."""
    permit = await store.acquire(scope, limit, wait)
    try:
        store.start([permit])
    except LimitError:
        store.release(permit)
        raise
    return permit


def in_flight(store: LocalPermitStore, scope: Scope) -> int:
    counter = store._counters.get(scope.id)
    return counter.in_flight if counter else 0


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
