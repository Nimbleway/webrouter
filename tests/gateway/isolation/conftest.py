"""Fixtures for the isolation contract: the fake vendor behind both backends, offline, and the pool under test.

To run the contract against another pool, override ``make_pool`` in a conftest nearer the tests: it takes the
credential sets and a router factory and returns a :class:`~tests.gateway.isolation.pool.RouterPool`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

import pytest

from tests.fixtures.fake_provider.conftest import offline as offline
from tests.gateway.isolation.accounts import ALIASES, CHAIN, FIRST, async_router, sync_router
from tests.gateway.isolation.pool import Keys, ReferencePool, RouterFactory, RouterPool
from tests.gateway.isolation.vendor import RotatingVendor
from web_router import AsyncWebRouter, WebRouter

MakePool = Callable[[Mapping[str, Keys], RouterFactory[Any]], RouterPool[Any]]


@pytest.fixture
def vendor() -> Iterator[RotatingVendor]:
    """The fake vendor behind ``vendor-a`` and ``vendor-b``, knowing every key of both versions of both sets."""
    fake = RotatingVendor(ALIASES)
    with fake.installed(*CHAIN, methods=["search"]):
        yield fake


@pytest.fixture
def make_pool() -> MakePool:
    """Builds the pool under test; override it to run the contract against another pool."""
    return ReferencePool


@pytest.fixture
def pool(vendor: RotatingVendor, make_pool: MakePool) -> RouterPool[WebRouter]:
    """A pool of sync routers over the first version of each credential set."""
    return make_pool(FIRST, sync_router)


@pytest.fixture
def apool(vendor: RotatingVendor, make_pool: MakePool) -> RouterPool[AsyncWebRouter]:
    """A pool of async routers over the first version of each credential set."""
    return make_pool(FIRST, async_router)
