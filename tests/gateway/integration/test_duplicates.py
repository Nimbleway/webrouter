"""Duplicates sent at once, or again later, reach the vendor once and are billed once.

Retries of one retry key race with request ids of their own; copies of one request id race without a retry key.
Exactly one copy is sent; the rest are refused before anything goes out, each giving back any hold it took. A
retry after the call ended, a 502 included, is answered from its claim and never sent again.
"""

from __future__ import annotations

import asyncio

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.integration.conftest import WIDE, Rig
from tests.gateway.integration.trace import dump, ledger_problems, micros, traces, violations
from tests.gateway.isolation.accounts import alias
from web_router_gateway.execution import Call, ExecutionCode, ExecutionError, Executor
from web_router_gateway.requests import ClaimCode, ClaimError

COPIES = 12
ALLOWED = {WIDE.kid: (None, frozenset({alias("s2", 1)}))}
SEARCH = Call("search", {"query": "dup"}, "auto")


async def _attempt(executor: Executor, request_id: str, retry_key: str | None) -> str:
    """Run one copy; returns ``sent``, or the code it was refused with."""
    try:
        await executor.run(WIDE, SEARCH, request_id=request_id, retry_key=retry_key)
    except (ClaimError, ExecutionError) as refused:
        return str(refused.code)
    return "sent"


def _checked(rig: Rig, vendor: FakeVendor, request_ids: list[str]) -> int:
    (trace,) = traces(vendor.ledger.calls, rig.engine, {"dup": (WIDE.kid, request_ids)})
    dump([trace], rig.target.dialect)
    assert violations([trace], ALLOWED) == []
    assert ledger_problems(rig.engine) == []
    return trace.charged_micros


async def test_racing_retries_of_one_key_are_sent_once(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.ok(0.001, delay_s=0.3))
    executor = rig.executor()
    request_ids = [f"retry-{n:02d}" for n in range(COPIES)]

    outcomes = await asyncio.gather(*(_attempt(executor, rid, "key-1") for rid in request_ids))
    late = await _attempt(executor, "retry-late", "key-1")

    assert outcomes.count("sent") == 1
    assert set(outcomes) == {"sent", ClaimCode.IN_PROGRESS}
    assert late == ClaimCode.ALREADY_COMPLETED
    assert len(vendor.ledger.calls) == 1
    assert _checked(rig, vendor, [*request_ids, "retry-late"]) == micros(0.001)


async def test_racing_copies_of_one_request_id_are_sent_once(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.ok(0.001, delay_s=0.3))
    executor = rig.executor()

    outcomes = await asyncio.gather(*(_attempt(executor, "same-id", None) for _ in range(COPIES)))

    assert outcomes.count("sent") == 1
    assert set(outcomes) == {"sent", ExecutionCode.DUPLICATE_REQUEST_ID}
    assert len(vendor.ledger.calls) == 1
    assert _checked(rig, vendor, ["same-id"]) == micros(0.001)


async def test_a_retry_after_every_backend_lost_the_answer_is_not_sent_again(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.lost(0.001)).script("vendor-b", "search", Step.lost(0.002))
    executor = rig.executor()

    first = await _attempt(executor, "lost-1", "key-2")
    retries = await asyncio.gather(*(_attempt(executor, f"lost-{n}", "key-2") for n in range(2, 6)))

    assert first == ExecutionCode.PROVIDER_ERROR
    assert set(retries) == {ClaimCode.ALREADY_COMPLETED}
    assert [call.fate for call in vendor.ledger.calls] == ["lost", "lost"]
    assert _checked(rig, vendor, [f"lost-{n}" for n in range(1, 6)]) == micros(0.003)
