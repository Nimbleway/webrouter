"""A restricted and an unrestricted key share one pooled router; only the authorized call reaches the fallback.

Both keys run on credential set ``shared``, so they lease the same router. ``vendor-a`` fails; the wide key falls
back to ``vendor-b`` and the narrow key, granted ``vendor-a`` alone, gets 502 with ``vendor-b`` never called for
it. A failed attempt is billed at its estimate, as the library charges it, since its vendor reported no cost.
Each attempt's hold posts its own spend event, with its attempt and outbox row, under the call's request id;
all are committed before the call answers, and are all there after a restart.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from sqlalchemy import select
from tests.candidates_helpers import Shown
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import KEYS, NARROW, SET, WIDE, Rig, new_id, search
from tests.gateway.isolation.accounts import config as router_config
from tests.gateway.isolation.gateway_adapter import GatewayPool

from web_router import AsyncWebRouter, RouteDecision
from web_router_gateway.execution import ExecutionCode, ExecutionError
from web_router_gateway.storage.events import pending
from web_router_gateway.storage.models import attempt_events, budget_windows, spend_events


async def test_only_the_authorized_call_reaches_the_fallback(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.fail(503), Step.fail(503))
    vendor.script("vendor-b", "search", Step.ok(0.002))
    executor = rig.executor()

    with pytest.raises(ExecutionError) as refused:
        await executor.run(NARROW, search("narrow-call"), request_id=new_id())
    served = await executor.run(WIDE, search("wide-call"), request_id=new_id())

    assert refused.value.code is ExecutionCode.PROVIDER_ERROR
    assert refused.value.status == 502
    assert "vendor-b" not in refused.value.message
    assert served.response.provider == "vendor-b"
    assert served.charged_micros == 1000 + 2000  # vendor-a's failure at its estimate, vendor-b as reported
    assert [(c.subject, c.provider, c.alias) for c in vendor.ledger.calls] == [
        ("narrow-call", "vendor-a", SET),
        ("wide-call", "vendor-a", SET),
        ("wide-call", "vendor-b", SET),
    ]


async def test_spend_attempts_and_outbox_survive_a_restart(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.fail(503))
    vendor.script("vendor-b", "search", Step.ok(0.002))
    request_id = new_id()
    await rig.executor().run(WIDE, search("wide-call"), request_id=request_id)

    store = rig.reopen()

    with store.engine.connect() as connection:
        outbox = pending(connection)
        with connection.begin():
            spends = connection.execute(select(spend_events).order_by(spend_events.c.reservation_id)).mappings().all()
            attempts = connection.execute(select(attempt_events, spend_events.c.reservation_id).join(spend_events))
            providers = sorted((row.reservation_id, row.provider, row.outcome) for row in attempts)
            spent = connection.execute(select(budget_windows.c.spent_micros)).scalars().all()
    fallback = f"{request_id}:1"
    assert [(entry.reservation_id, entry.kind) for entry in outbox] == [(request_id, "settle"), (fallback, "settle")]
    assert [(s["request_id"], s["amount_micros"], s["key_id"], s["outcome"]) for s in spends] == [
        (request_id, 1000, WIDE.kid, "failed"),
        (request_id, 2000, WIDE.kid, "answered"),
    ]
    assert providers == [(request_id, "vendor-a", "failed"), (fallback, "vendor-b", "answered")]
    assert spent == [3000]


async def test_a_failed_call_is_billed_for_what_it_sent(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.fail(503))
    request_id = new_id()

    with pytest.raises(ExecutionError):
        await rig.executor().run(NARROW, search("narrow-call"), request_id=request_id)

    with rig.engine.connect() as connection, connection.begin():
        spend = connection.execute(select(spend_events)).mappings().one()
    assert (spend["reservation_id"], spend["kind"], spend["outcome"]) == (request_id, "settle", "failed")
    assert spend["selected_backend"] is None


async def test_a_fallback_the_router_appends_is_checked_before_it_is_sent(rig: Rig, vendor: FakeVendor) -> None:
    """A router names only ``vendor-a``; ``auto`` appends ``vendor-b`` behind it, and the narrow key never sends it."""
    vendor.script("vendor-a", "search", Step.fail(503), Step.fail(503))
    shown = Shown(RouteDecision(attempts=["search:vendor-a"]))

    def routed(backend_keys: Mapping[str, str]) -> AsyncWebRouter:
        return AsyncWebRouter(provider_config=router_config(backend_keys), use_environment=False, router=shown)

    rig.pool.close()
    rig.pool = GatewayPool({SET: KEYS}, routed).pool
    executor = rig.executor()
    with pytest.raises(ExecutionError):
        await executor.run(NARROW, search("narrow-call"), request_id=new_id())
    served = await executor.run(WIDE, search("wide-call"), request_id=new_id())

    assert served.response.provider == "vendor-b"  # the appended fallback runs for the key granted it
    assert [(c.subject, c.provider) for c in vendor.ledger.calls] == [
        ("narrow-call", "vendor-a"),
        ("wide-call", "vendor-a"),
        ("wide-call", "vendor-b"),
    ]
