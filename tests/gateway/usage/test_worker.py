"""Gateways that count in the background never count a charge twice, and go on after one stops."""

from __future__ import annotations

import asyncio
import contextlib

import pytest

from tests.gateway.accounting.db import Store
from tests.gateway.usage.helpers import DAY, charge, hold, on, totals
from web_router_gateway.storage.events import pending
from web_router_gateway.usage import worker

WRITERS, EACH = 4, 15


def _charge_all(writer: Store, name: str) -> None:
    for n in range(EACH):
        charge(writer, f"{name}-{n}", 100, on(DAY))


def _left(store: Store) -> int:
    ((position,),) = store.db.rows("SELECT position FROM usage_cursor")
    return len(pending(store.db.connection, int(position)))


async def _counted(store: Store) -> None:
    async with asyncio.timeout(20):
        while _left(store):
            await asyncio.sleep(0.01)


async def test_two_gateways_count_each_charge_once_while_calls_settle_and_one_stops(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker, "INTERVAL_SECONDS", 0.001)
    monkeypatch.setattr(worker, "BATCH", 3)
    hold(store, "opens the budget's window")
    writers = [Store(store.dialect, store.engine) for _ in range(WRITERS)]
    stopping, running = (asyncio.create_task(worker.count_usage(store.engine)) for _ in range(2))
    settling = [asyncio.to_thread(_charge_all, writer, str(n)) for n, writer in enumerate(writers)]
    asyncio.get_running_loop().call_later(0.05, stopping.cancel)
    await asyncio.gather(*settling)
    await _counted(store)
    await asyncio.sleep(0.05)  # passes that find nothing new
    charge(store, "after a quiet spell", 100, on(DAY))
    await _counted(store)
    running.cancel()
    for task in (stopping, running):
        with contextlib.suppress(asyncio.CancelledError):
            await task
    for writer in writers:
        writer.close()

    charges = WRITERS * EACH + 1
    assert totals(store) == [(str(DAY), "red", charges, charges * 100, 0, 0)]
