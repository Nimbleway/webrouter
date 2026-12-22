"""The in-memory permit store checks the rate both before and after a caller waits for a slot."""

from __future__ import annotations

import asyncio

import pytest

from web_router_gateway.config.schema_limits import Limit
from web_router_gateway.limits import LimitCode, LimitError, LocalPermitStore, Scope

KEY = Scope("key", "kid000000001")


async def test_a_call_over_the_rate_is_refused_without_waiting_for_a_slot(store: LocalPermitStore) -> None:
    limit = Limit(max_concurrency=1, rpm=1)
    await store.acquire(KEY, limit, 0)
    with pytest.raises(LimitError) as refused:
        await asyncio.wait_for(store.acquire(KEY, limit, 30), 1)
    assert refused.value.code is LimitCode.RATE_LIMITED


async def test_a_rate_that_filled_during_the_wait_refuses_the_waiting_call(store: LocalPermitStore) -> None:
    limit = Limit(max_concurrency=1, rpm=2)
    first = await store.acquire(KEY, limit, 0)
    waiting = asyncio.create_task(store.acquire(KEY, limit, 5))
    await asyncio.sleep(0)
    await first.release()
    await (await store.acquire(KEY, limit, 0)).release()  # takes the freed slot, and the last start, first
    with pytest.raises(LimitError) as refused:
        await waiting
    assert refused.value.code is LimitCode.RATE_LIMITED
