"""Fixtures for the isolation contract: the fake vendor behind both backends, offline, and the pool under test.

To run the contract against another pool, add its constructor to :data:`POOLS`: it takes the credential sets and a
router factory and returns a :class:`~tests.gateway.isolation.pool.RouterPool`. Every test then runs once per pool.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

import pytest

from tests.fixtures.fake_provider.conftest import offline as offline
from tests.gateway.isolation.accounts import ALIASES, CHAIN, FIRST, async_router, sync_router
from tests.gateway.isolation.gateway_adapter import GatewayPool
from tests.gateway.isolation.pool import Keys, ReferencePool, RouterFactory, RouterPool
from tests.gateway.isolation.vendor import RotatingVendor
from web_router import AsyncWebRouter, WebRouter

MakePool = Callable[[Mapping[str, Keys], RouterFactory[Any]], RouterPool[Any]]
POOLS: list[MakePool] = [ReferencePool, GatewayPool]
"""Every pool the contract runs against."""


@pytest.fixture
def vendor() -> Iterator[RotatingVendor]:
    """The fake vendor behind ``vendor-a`` and ``vendor-b``, knowing every key of both versions of both sets."""
    fake = RotatingVendor(ALIASES)
    with fake.installed(*CHAIN, methods=["search"]):
        yield fake


@pytest.fixture(params=POOLS, ids=lambda make: getattr(make, "__name__", repr(make)))
def make_pool(request: pytest.FixtureRequest) -> MakePool:
    """Builds the pool under test, once for each of :data:`POOLS`."""
    pool: MakePool = request.param
    return pool


@pytest.fixture
def pool(vendor: RotatingVendor, make_pool: MakePool) -> RouterPool[WebRouter]:
    """A pool of sync routers over the first version of each credential set."""
    return make_pool(FIRST, sync_router)


@pytest.fixture
def apool(vendor: RotatingVendor, make_pool: MakePool) -> RouterPool[AsyncWebRouter]:
    """A pool of async routers over the first version of each credential set."""
    return make_pool(FIRST, async_router)
