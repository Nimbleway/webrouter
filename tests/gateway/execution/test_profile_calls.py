"""Which calls run on the team's routing profile: auto in any spelling, and never a call that names its backend."""

from __future__ import annotations

from collections.abc import Iterator, Mapping

import pytest
from sqlalchemy import select
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import KEYS, SET, WIDE, Rig, config, new_id, search
from tests.gateway.execution.test_key_budgets import keyed, windows
from tests.gateway.isolation.accounts import config as backend_config
from tests.gateway.isolation.gateway_adapter import GatewayPool

from web_router import AsyncWebRouter, InvalidParameterError
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant
from web_router_gateway.storage.models import budget_reservations


async def test_a_named_backend_runs_while_the_teams_profile_is_refused(rig: Rig, vendor: FakeVendor) -> None:
    executor = rig.executor(grants=lambda _: Grant(SET, profile="ranked", routing_refused=True))

    served = await executor.run(WIDE, search("call", provider="vendor-b"), request_id=new_id())
    with pytest.raises(ExecutionError) as refused:
        await executor.run(WIDE, search("call"), request_id=new_id())

    with pytest.raises(ExecutionError) as racing:  # max is refused for every key, before any routing
        await executor.run(WIDE, search("call", provider="max"), request_id=new_id())

    assert served.response.provider == "vendor-b"
    assert refused.value.code is ExecutionCode.ROUTING_UNAVAILABLE
    assert racing.value.code is ExecutionCode.VENDOR_NOT_ALLOWED
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-b"]


@pytest.mark.parametrize("provider", ["AUTO", "search:auto"])
async def test_auto_in_any_spelling_is_held_and_routed_as_auto(rig: Rig, vendor: FakeVendor, provider: str) -> None:
    executor = rig.executor()
    routed = await executor.run(WIDE, search("call"), request_id=(first := new_id()))
    spelled = await executor.run(WIDE, search("call", provider=provider), request_id=(second := new_id()))

    held = _held(rig)
    assert spelled.response.provider == routed.response.provider and held[second] == held[first] > 0


@pytest.mark.parametrize("unpriced", ["deny", "flat:0.001"])
@pytest.mark.parametrize("provider", ["auto:fast", "search:auto:deep", "extract:auto"])
async def test_auto_with_a_mode_or_another_method_is_refused(
    rig: Rig, vendor: FakeVendor, provider: str, unpriced: str
) -> None:
    # A flat price would serve it, but one hold cannot cover where it goes.
    gateway = config(policy={"default": {"unpriced": unpriced}})
    with pytest.raises(InvalidParameterError):
        await rig.executor(gateway).run(WIDE, search("call", provider=provider), request_id=new_id())

    assert _held(rig) == {} and not vendor.ledger.calls


async def test_a_key_refused_the_method_hears_so_whatever_auto_it_spelled(rig: Rig) -> None:
    executor = rig.executor(grants=lambda _principal: Grant(SET, methods=frozenset({"extract"})))
    with pytest.raises(ExecutionError) as refused:
        await executor.run(WIDE, search("call", provider="auto:fast"), request_id=new_id())

    assert refused.value.code is ExecutionCode.METHOD_NOT_ALLOWED


@pytest.fixture
def b_first(rig: Rig) -> Iterator[Rig]:
    """The rig on a router that sends ``vendor-b``, the dearer, before the ``vendor-a`` the estimate lists first."""
    accurate = {"prefer": "accurate", "accuracy": {"search": {"vendor-b": 1.0}}}

    def build(keys: Mapping[str, str]) -> AsyncWebRouter:
        config = backend_config(keys)
        return AsyncWebRouter(provider_config=config, use_environment=False, router="preferred", router_config=accurate)

    default, rig.pool = rig.pool, GatewayPool({SET: KEYS}, build).pool
    yield rig
    rig.pool.close()
    rig.pool = default


@pytest.mark.parametrize(("limit", "served"), [(2500, True), (1500, False)])
async def test_a_dearer_vendor_sent_first_holds_its_own_price_alone(
    b_first: Rig, vendor: FakeVendor, limit: int, served: bool
) -> None:
    key = keyed(b_first, limit, hard=True)  # vendor-b costs 2000, vendor-a 1000
    vendor.script("vendor-b", "search", Step.ok(0.002))
    run = b_first.executor(grants=lambda _: Grant(SET)).run(key, search("call"), request_id=new_id())
    if served:
        await run
    else:
        with pytest.raises(ExecutionError) as refused:
            await run
        assert refused.value.code is ExecutionCode.BUDGET_EXCEEDED
    assert [call.provider for call in vendor.ledger.calls] == (["vendor-b"] if served else [])
    assert windows(b_first)[f"key:{key.kid}:day"] == ((2000 if served else 0), 0)


def _held(rig: Rig) -> dict[str, int]:
    columns = (budget_reservations.c.id, budget_reservations.c.amount_micros)
    with rig.engine.connect() as connection, connection.begin():
        return {row.id: row.amount_micros for row in connection.execute(select(*columns))}
