"""Faults in one of two Gateway processes on one PostgreSQL database stay in that process and are billed once.

``narrow`` runs on ``s1`` and may reach only ``vendor-a``; ``wide`` runs on ``s2`` and may reach both. Calls go to
the two processes in turn. A refusal never sends ``narrow`` to ``vendor-b`` from either process, and a set poisoned
in one process is carried by that process's calls alone. A process killed before it sends, or after it commits, does
not stop the other; once both run recovery at the same time, what the killed calls held is charged exactly once.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict
from pathlib import Path

import pytest
from sqlalchemy import update

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.ledger import UNKNOWN
from tests.gateway.integration.conftest import Rig
from tests.gateway.integration.gateway_process import SENT
from tests.gateway.integration.kill_child import CHARGE_USD
from tests.gateway.integration.processes import ok, pair
from tests.gateway.integration.trace import ledger_problems, micros, traces, violations
from tests.gateway.isolation.accounts import alias
from web_router_gateway.execution import ExecutionCode
from web_router_gateway.storage.models import budget_reservations as holds

pytestmark = pytest.mark.parametrize("target", ["postgres"], indirect=True)  # several processes need one server

PER_KEY = 4
DOWN_SECONDS = 3600


async def test_no_process_falls_back_where_a_key_may_not_go_or_carries_a_set_poisoned_in_the_other(
    rig: Rig, vendor: FakeVendor, tmp_path: Path
) -> None:
    async with pair(rig, tmp_path) as gateways:
        narrow, narrow_key = gateways.key("s1", ["vendor-a"])
        wide, wide_key = gateways.key("s2")
        processes = [await gateways.start(), await gateways.start()]
        refusals = [asdict(Step.fail(503) if n % 2 else Step.ok(0.001)) for n in range(4 * PER_KEY)]
        await gateways.each("script", provider="vendor-a", steps=refusals)
        await gateways.each("script", provider="vendor-b", steps=ok(0.002, 2 * PER_KEY))
        keys = {narrow_key.kid: narrow, wide_key.kid: wide}
        calls = {f"{kid}-{label}-{n}": kid for label in ("before", "after") for kid in keys for n in range(PER_KEY)}

        async def run(subject: str) -> str:
            n = int(subject.rsplit("-", 1)[1])
            return str(
                await processes[n % 2].ask("run", token=keys[calls[subject]], subject=subject, request_id=subject)
            )

        before = [subject for subject in calls if "-before-" in subject]
        answered = dict(zip(before, await asyncio.gather(*map(run, before)), strict=True))
        await processes[0].ask("poison", credential_set="s1")
        after = [subject for subject in calls if "-after-" in subject]
        answered |= dict(zip(after, await asyncio.gather(*map(run, after)), strict=True))
        await gateways.merge(vendor)

    allowed = {
        narrow_key.kid: (frozenset({"vendor-a"}), frozenset({alias("s1", 1), UNKNOWN})),
        wide_key.kid: (None, frozenset({alias("s2", 1)})),
    }
    found = traces(vendor.ledger.calls, rig.engine, {subject: (kid, [subject]) for subject, kid in calls.items()})
    assert violations(found, allowed) == []
    assert ledger_problems(rig.engine) == []
    carried = set()
    for trace in found:
        poisoned_here = "-after-" in trace.subject and int(trace.subject.rsplit("-", 1)[1]) % 2 == 0
        carried |= {(trace.key_id, poisoned_here, call.alias) for call in trace.vendor}
        if trace.key_id == narrow_key.kid:  # one try on vendor-a: answered exactly when that try succeeded
            assert [call.provider for call in trace.vendor] == ["vendor-a"]
            assert (answered[trace.subject] == SENT) == (trace.vendor[0].fate == "ok")
        else:
            assert answered[trace.subject] == SENT and trace.vendor[-1].fate == "ok"
    assert carried == {
        (narrow_key.kid, False, alias("s1", 1)),
        (narrow_key.kid, True, UNKNOWN),
        (wide_key.kid, False, alias("s2", 1)),
        (wide_key.kid, True, alias("s2", 1)),
    }
    assert ExecutionCode.PROVIDER_ERROR in answered.values()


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
