"""A credential set poisoned mid-flight stays its own: no other key's call ever carries it, and nothing goes unbilled.

``NARROW`` runs on ``s1`` and ``WIDE`` on ``s2``, both on one router pool, concurrently, while ``vendor-a`` refuses
every other call. Halfway, ``s1`` is rotated to keys the vendor does not know (it books them ``unknown``). Calls
that leased before the rotation finish on ``s1@v1``; calls after it carry the poisoned keys; ``WIDE`` never carries
either, and ``NARROW`` never falls back to ``vendor-b``. Every call is billed once and every hold is closed.
"""

from __future__ import annotations

import asyncio

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.ledger import UNKNOWN
from tests.gateway.integration.conftest import GRANTS, NARROW, WIDE, Rig
from tests.gateway.integration.trace import ledger_problems, micros, traces, violations
from tests.gateway.isolation.accounts import CHAIN, alias
from web_router_gateway.auth import Principal
from web_router_gateway.execution import Call, ExecutionError, Executor

PER_KEY = 8
REACH_S = 30  # how long the first batch may take to reach vendor-a: a slow runner has needed more than 5 seconds
POISONED = {name: f"poisoned-s1-{name}" for name in CHAIN}
ALLOWED = {
    NARROW.kid: (GRANTS[NARROW.kid].providers, frozenset({alias("s1", 1), UNKNOWN})),
    WIDE.kid: (None, frozenset({alias("s2", 1)})),
}


async def _call(executor: Executor, principal: Principal, subject: str) -> ExecutionError | None:
    # a 502 when every backend the key may reach failed is still billed, which the trace checks
    try:
        await executor.run(principal, Call("search", {"query": subject}, "auto"), request_id=subject)
    except ExecutionError as error:
        return error
    return None


async def _reached(vendor: FakeVendor, started: list[asyncio.Task[ExecutionError | None]]) -> None:
    # a call takes its vendor-a step on arrival and is booked only after the step's delay; one that ends before
    # taking it would keep this waiting, so it fails the test at once with what that call raised or returned
    while (taken := 4 * PER_KEY - vendor.pending()[("vendor-a", "search")]) < len(started):
        ended = [task for task in started if task.done()]
        assert len(ended) <= taken, [task.result() for task in ended]
        await asyncio.sleep(0.001)


def _batch(label: str) -> dict[str, Principal]:
    return {f"{key.kid}-{label}-{n}": key for key in (NARROW, WIDE) for n in range(PER_KEY)}


async def test_a_set_poisoned_mid_flight_never_leaks_and_every_call_is_billed(rig: Rig, vendor: FakeVendor) -> None:
    # vendor-a refuses every other call of the 32; vendor-b has a step for every refusal WIDE may fall back from
    refusals = [Step.fail(503, delay_s=0.05) if n % 2 else Step.ok(0.001, delay_s=0.05) for n in range(4 * PER_KEY)]
    vendor.script("vendor-a", "search", *refusals).script("vendor-b", "search", *[Step.ok(0.002)] * (2 * PER_KEY))
    executor = rig.executor()
    before, after = _batch("before"), _batch("after")

    started = [asyncio.create_task(_call(executor, key, subject)) for subject, key in before.items()]
    await asyncio.wait_for(_reached(vendor, started), REACH_S)  # so every call of the first batch has leased
    drained = rig.gateway.rotate("s1", POISONED)
    finished = await asyncio.gather(*started, *(_call(executor, key, subject) for subject, key in after.items()))
    answered = {subject: outcome is None for subject, outcome in zip([*before, *after], finished, strict=True)}

    calls = {subject: (key.kid, [subject]) for subject, key in {**before, **after}.items()}
    found = traces(vendor.ledger.calls, rig.engine, calls)
    assert violations(found, ALLOWED) == []
    assert ledger_problems(rig.engine) == []
    assert ("vendor-a", "search") not in vendor.pending()
    for trace in found:  # billed what the vendor confirmed, plus the estimate of each refusal
        refused = sum(call.fate == "fail" for call in trace.vendor)
        assert len(trace.holds) == len(trace.vendor)  # one hold per attempt sent
        if trace.key_id == NARROW.kid:  # one try on vendor-a: answered exactly when that try succeeded
            assert [call.provider for call in trace.vendor] == ["vendor-a"]
            assert answered[trace.subject] == (trace.vendor[0].fate == "ok")
        else:  # WIDE falls back to vendor-b after a refusal, so it always gets an answer
            assert answered[trace.subject] and trace.vendor[-1].fate == "ok"
        assert trace.charged_micros == trace.confirmed_micros + refused * micros(0.001)
    carried = {(trace.key_id, trace.subject in before, call.alias) for trace in found for call in trace.vendor}
    assert carried == {
        (NARROW.kid, True, alias("s1", 1)),
        (NARROW.kid, False, UNKNOWN),
        (WIDE.kid, True, alias("s2", 1)),
        (WIDE.kid, False, alias("s2", 1)),
    }
    assert drained.wait(5)
