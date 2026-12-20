"""A credential set poisoned mid-flight stays its own: no other key's call ever carries it, and nothing goes unbilled.

``NARROW`` runs on ``s1`` and ``WIDE`` on ``s2``, both on one router pool, concurrently, while ``vendor-a`` refuses
every other call. Halfway, ``s1`` is rotated to keys the vendor does not know (it books them ``unknown``). Calls
that leased before the rotation finish on ``s1@v1``; calls after it carry the poisoned keys; ``WIDE`` never carries
either, and ``NARROW`` never falls back to ``vendor-b``. Every call is billed once and every hold is closed.
"""

from __future__ import annotations

import asyncio
import contextlib

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.ledger import UNKNOWN
from tests.gateway.integration.conftest import GRANTS, NARROW, WIDE, Rig
from tests.gateway.integration.trace import dump, ledger_problems, traces, violations
from tests.gateway.isolation.accounts import CHAIN, alias
from web_router_gateway.auth import Principal
from web_router_gateway.execution import Call, ExecutionError, Executor

PER_KEY = 8
POISONED = {name: f"poisoned-s1-{name}" for name in CHAIN}
ALLOWED = {
    NARROW.kid: (GRANTS[NARROW.kid].providers, frozenset({alias("s1", 1), UNKNOWN})),
    WIDE.kid: (None, frozenset({alias("s2", 1)})),
}


async def _call(executor: Executor, principal: Principal, subject: str) -> None:
    # a 502 when every backend the key may reach failed is still billed, which the trace checks
    with contextlib.suppress(ExecutionError):
        await executor.run(principal, Call("search", {"query": subject}, "auto"), request_id=subject)


def _batch(label: str) -> dict[str, Principal]:
    return {f"{key.kid}-{label}-{n}": key for key in (NARROW, WIDE) for n in range(PER_KEY)}


async def test_a_set_poisoned_mid_flight_never_leaks_and_every_call_is_billed(rig: Rig, vendor: FakeVendor) -> None:
    refusals = [Step.fail(503, delay_s=0.05) if n % 2 else Step.ok(0.001, delay_s=0.05) for n in range(2 * PER_KEY)]
    vendor.script("vendor-a", "search", *refusals)
    executor = rig.executor()
    before, after = _batch("before"), _batch("after")

    started = [asyncio.create_task(_call(executor, key, subject)) for subject, key in before.items()]
    await asyncio.sleep(0.02)  # every call of the first batch has leased its router
    drained = rig.gateway.rotate("s1", POISONED)
    await asyncio.gather(*started, *(_call(executor, key, subject) for subject, key in after.items()))

    calls = {subject: (key.kid, [subject]) for subject, key in {**before, **after}.items()}
    found = traces(vendor.ledger.calls, rig.engine, calls)
    dump(found, rig.target.dialect)
    assert violations(found, ALLOWED) == []
    assert ledger_problems(rig.engine) == []
    assert all(len(trace.holds) == 1 and trace.vendor for trace in found)
    carried = {(trace.key_id, trace.subject in before, call.alias) for trace in found for call in trace.vendor}
    assert carried == {
        (NARROW.kid, True, alias("s1", 1)),
        (NARROW.kid, False, UNKNOWN),
        (WIDE.kid, True, alias("s2", 1)),
        (WIDE.kid, False, alias("s2", 1)),
    }
    assert drained.wait(5)
