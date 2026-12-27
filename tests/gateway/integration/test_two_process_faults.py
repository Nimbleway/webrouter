"""Faults in one of two Gateway processes on one PostgreSQL database stay in that process and are billed once.

A process killed before it sends, or after it commits, does not stop the other; once both run recovery at the same
time, what the killed calls held is charged exactly once.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from sqlalchemy import update

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.integration.conftest import Rig
from tests.gateway.integration.gateway_process import SENT
from tests.gateway.integration.kill_child import CHARGE_USD
from tests.gateway.integration.processes import ok, pair
from tests.gateway.integration.trace import ledger_problems, micros, traces, violations
from tests.gateway.isolation.accounts import alias
from web_router_gateway.storage.models import budget_reservations as holds

pytestmark = pytest.mark.parametrize("target", ["postgres"], indirect=True)  # several processes need one server

DOWN_SECONDS = 3600


async def test_a_killed_process_leaves_the_other_serving_and_recovery_in_both_charges_its_holds_once(
    rig: Rig, vendor: FakeVendor, tmp_path: Path
) -> None:
    async with pair(rig, tmp_path) as gateways:
        token, key = gateways.key("s2")
        first, second = await gateways.start(), await gateways.start()
        await gateways.each("script", provider="vendor-a", steps=ok(CHARGE_USD, 2))

        await first.ask("arm", point="before_send")
        killed = asyncio.ensure_future(first.ask("run", token=token, subject="unsent", request_id="unsent"))
        await gateways.kill(first)
        assert await second.ask("run", token=token, subject="served-1", request_id="served-1") == SENT
        restarted = await gateways.start()
        await restarted.ask("script", provider="vendor-a", steps=ok(CHARGE_USD, 1))
        await second.ask("arm", point="after_commit")
        committed = asyncio.ensure_future(second.ask("run", token=token, subject="committed", request_id="committed"))
        await gateways.kill(second)
        assert await restarted.ask("run", token=token, subject="served-2", request_id="served-2") == SENT
        await gateways.start()

        with rig.engine.begin() as connection:  # as if both had been down an hour
            connection.execute(update(holds).values(expires_at=int(time.time()) - DOWN_SECONDS))
        passes = await gateways.each("recover")
        again = await gateways.each("recover")
        await gateways.merge(vendor)

    assert isinstance(killed.exception(), ConnectionError)  # each process died with its call unanswered
    assert isinstance(committed.exception(), ConnectionError)
    assert (sorted(passes), again) == ([0, 1], [0, 0])
    subjects = ("unsent", "committed", "served-1", "served-2")
    found = {
        trace.subject: trace for trace in traces(vendor.ledger.calls, rig.engine, {s: (key.kid, [s]) for s in subjects})
    }
    assert violations(found.values(), {key.kid: (None, frozenset({alias("s2", 1)}))}) == []
    assert ledger_problems(rig.engine) == []
    unsent = found.pop("unsent")
    assert (unsent.vendor, unsent.holds[0].assumed, unsent.charged_micros) == ((), True, micros(0.001))
    for trace in found.values():
        assert trace.charged_micros == trace.confirmed_micros == micros(CHARGE_USD)
