"""A paid call leases its router without holding up the event loop, however long its secrets take to read."""

from __future__ import annotations

import asyncio
from threading import Event

import pytest
from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.execution.conftest import WIDE, Rig, new_id, search


async def test_a_slow_lease_does_not_hold_up_another_call(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    read, reading, finish, timed_out = rig.pool._resolve, Event(), Event(), []

    def first_read_is_slow(set_id: str) -> object:
        if not reading.is_set():
            reading.set()
            timed_out.append(not finish.wait(5))
        return read(set_id)

    monkeypatch.setattr(rig.pool, "_resolve", first_read_is_slow)
    executor = rig.executor()
    slow = asyncio.create_task(executor.run(WIDE, search("slow"), request_id=new_id()))
    await asyncio.to_thread(reading.wait, 5)

    await executor.run(WIDE, search("quick"), request_id=new_id())
    finish.set()
    await slow

    assert timed_out == [False]
    assert [call.subject for call in vendor.ledger.calls] == ["quick", "slow"]
