"""Two Gateway processes on one PostgreSQL database act as one Gateway: one claim, one budget and one key state.

Each call is a search for its subject, sent to the processes in turn. A closed vendor gate in both processes holds
the calls that got through on arrival, so the racing copies' refusals come back first and the test then lets the
held calls finish: no test here waits on a timer.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.execution.test_key_budgets import windows
from tests.gateway.integration.conftest import Rig
from tests.gateway.integration.gateway_process import SENT
from tests.gateway.integration.processes import all_but, ok, pair
from tests.gateway.integration.trace import checked, ledger_problems, micros, traces, violations
from tests.gateway.isolation.accounts import alias
from web_router_gateway.admin.budgets import set_budget
from web_router_gateway.auth import AuthCode
from web_router_gateway.auth.cache import VERSION_CHECK_SECONDS
from web_router_gateway.execution import ExecutionCode
from web_router_gateway.requests import ClaimCode

pytestmark = pytest.mark.parametrize("target", ["postgres"], indirect=True)  # several processes need one server

PER_PROCESS = 6


async def test_one_retry_key_sent_to_both_processes_at_once_is_sent_and_charged_once(
    rig: Rig, vendor: FakeVendor, tmp_path: Path
) -> None:
    async with pair(rig, tmp_path) as gateways:
        token, key = gateways.key("s2")
        processes = [await gateways.start(), await gateways.start()]
        await gateways.each("script", provider="vendor-a", steps=ok(0.001, 1))
        await gateways.each("gate", open_=False)
        ids = [f"retry-{n:02d}" for n in range(2 * PER_PROCESS)]
        racing = [
            asyncio.ensure_future(
                processes[n % 2].ask("run", token=token, subject="dup", request_id=rid, retry_key="k")
            )
            for n, rid in enumerate(ids)
        ]
        await all_but(gateways, racing, 1)
        await gateways.each("gate", open_=True)
        outcomes = await asyncio.gather(*racing)
        late = [await process.ask("run", token=token, subject="dup", request_id=f"late-{n}", retry_key="k")
                for n, process in enumerate(processes)]  # fmt: skip
        await gateways.merge(vendor)

    assert outcomes.count(SENT) == 1
    assert set(outcomes) == {SENT, ClaimCode.IN_PROGRESS}
    assert late == [ClaimCode.ALREADY_COMPLETED] * 2
    allowed = {key.kid: (None, frozenset({alias("s2", 1)}))}
    trace = checked(rig, vendor, allowed, "dup", key, [*ids, "late-0", "late-1"])
    assert len(trace.vendor) == 1
    assert trace.charged_micros == micros(0.001)


async def test_a_hard_key_budget_holds_while_both_processes_take_its_calls_at_once(
    rig: Rig, vendor: FakeVendor, tmp_path: Path
) -> None:
    async with pair(rig, tmp_path) as gateways:
        token, key = gateways.key("s2")
        set_budget(rig.engine, key.kid, "day", 3500, hard=True)  # room for 3 holds of 0.001
        processes = [await gateways.start(), await gateways.start()]
        await gateways.each("script", provider="vendor-a", steps=ok(0.001, PER_PROCESS))
        await gateways.each("gate", open_=False)
        subjects = [f"budget-{n:02d}" for n in range(2 * PER_PROCESS)]
        racing = [
            asyncio.ensure_future(processes[n % 2].ask("run", token=token, subject=subject, request_id=subject))
            for n, subject in enumerate(subjects)
        ]
        await all_but(gateways, racing, 3)
        await gateways.each("gate", open_=True)
        outcomes = await asyncio.gather(*racing)
        await gateways.merge(vendor)

    assert sorted(outcomes) == sorted([SENT] * 3 + [ExecutionCode.BUDGET_TEMPORARILY_RESERVED] * (2 * PER_PROCESS - 3))
    assert len(vendor.ledger.calls) == 3
    assert windows(rig)[f"key:{key.kid}:day"] == (3000, 0)
    found = traces(vendor.ledger.calls, rig.engine, {subject: (key.kid, [subject]) for subject in subjects})
    assert violations(found, {key.kid: (None, frozenset({alias("s2", 1)}))}) == []
    assert ledger_problems(rig.engine) == []


async def test_a_key_disabled_through_one_process_is_refused_by_the_other_within_its_version_check(
    rig: Rig, vendor: FakeVendor, tmp_path: Path
) -> None:
    async with pair(rig, tmp_path) as gateways:
        token, key = gateways.key("s2")
        disabling, serving = await gateways.start(), await gateways.start()
        await serving.ask("script", provider="vendor-a", steps=ok(0.001, 1))
        assert await serving.ask("run", token=token, subject="before", request_id="before") == SENT  # now cached

        assert await disabling.ask("disable", kid=key.kid)
        disabled = time.monotonic()
        while (seen := await serving.ask("authenticate", token=token)) == SENT:
            assert time.monotonic() - disabled < 2 * VERSION_CHECK_SECONDS, "the other process still takes the key"
        after = await serving.ask("run", token=token, subject="after", request_id="after")
        await gateways.merge(vendor)

    assert seen == after == AuthCode.KEY_DISABLED
    assert [call.subject for call in vendor.ledger.calls] == ["before"]
