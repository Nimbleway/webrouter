"""Every refusal happens before a provider is called: the vendor's ledger stays empty and nothing stays held."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import GRANTS, NARROW, SET, TEAM, WIDE, Rig, config, new_id, prices, search

from web_router import AsyncWebRouter
from web_router.exceptions import DeadlineExceededError
from web_router.routing import PriceSnapshot
from web_router.routing.price_snapshot import PriceKey
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.budgets import reserve
from web_router_gateway.execution import ExecutionCode, ExecutionError, Executor, Grant
from web_router_gateway.execution.windows import windows_for
from web_router_gateway.providers import CredentialError, PoolClosedError, PoolFullError
from web_router_gateway.requests import ClaimCode, ClaimError
from web_router_gateway.storage.models import budget_reservations

ONLY_A: dict[PriceKey, float] = {("search", "vendor-a", None): 0.001}


def team_budget(limit_usd: float) -> dict[str, object]:
    return {"teams": [{"id": TEAM, "budgets": [{"limit_usd": limit_usd, "period": "day"}]}]}


async def refused(executor: Executor, *args: object, **kwargs: object) -> ExecutionError:
    with pytest.raises(ExecutionError) as caught:
        await executor.run(*args, request_id=new_id(), **kwargs)  # type: ignore[arg-type]
    return caught.value


def held(rig: Rig) -> list[str]:
    with rig.engine.connect() as connection, connection.begin():
        return list(connection.execute(select(budget_reservations.c.state)).scalars())


async def test_a_method_outside_the_grant_is_refused(rig: Rig, vendor: FakeVendor) -> None:
    executor = rig.executor(grants=lambda _: Grant(SET, methods=frozenset({"extract"})))
    error = await refused(executor, WIDE, search("call"))
    assert (error.status, error.code) == (403, ExecutionCode.METHOD_NOT_ALLOWED)
    assert not vendor.ledger.calls and held(rig) == []


async def test_a_named_provider_outside_the_grant_is_refused(rig: Rig, vendor: FakeVendor) -> None:
    error = await refused(rig.executor(), NARROW, search("call", provider="vendor-b"))
    assert (error.status, error.code) == (403, ExecutionCode.VENDOR_NOT_ALLOWED)
    assert not vendor.ledger.calls and held(rig) == []


async def test_a_named_provider_inside_the_grant_is_the_only_one_called(rig: Rig, vendor: FakeVendor) -> None:
    served = await rig.executor().run(WIDE, search("call", provider="vendor-b"), request_id=new_id())
    assert served.response.provider == "vendor-b"
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-b"]
    assert held(rig) == ["settled"]  # no cap, so no hook: the first hold covers the named backend


async def test_an_unpriced_backend_is_passed_over_by_default(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.fail(503))
    executor = rig.executor(prices=lambda: PriceSnapshot(version="only-a", overrides=ONLY_A))
    error = await refused(executor, WIDE, search("call"))
    assert error.code is ExecutionCode.PROVIDER_ERROR
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-a"] and "held" not in held(rig)


async def test_a_chain_with_no_priced_backend_is_denied_by_default(rig: Rig, vendor: FakeVendor) -> None:
    executor = rig.executor(prices=lambda: PriceSnapshot(version="none", overrides={}))
    error = await refused(executor, WIDE, search("call"))
    assert (error.status, error.code) == (422, ExecutionCode.UNPRICED_DENIED)
    assert not vendor.ledger.calls and held(rig) == []


async def test_an_unpriced_backend_the_key_cannot_reach_is_not_priced(rig: Rig, vendor: FakeVendor) -> None:
    executor = rig.executor(prices=lambda: PriceSnapshot(version="only-a", overrides=ONLY_A))
    served = await executor.run(NARROW, search("call"), request_id=new_id())
    assert served.response.provider == "vendor-a"


async def test_unmetered_runs_an_unpriced_backend(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.fail(503))
    gateway = config(policy={"default": {"unpriced": "unmetered"}})
    executor = rig.executor(gateway, prices=lambda: PriceSnapshot(version="only-a", overrides=ONLY_A))
    served = await executor.run(WIDE, search("call"), request_id=new_id())
    assert served.response.provider == "vendor-b"


async def test_a_spent_budget_refuses_with_402(rig: Rig, vendor: FakeVendor) -> None:
    error = await refused(rig.executor(config(**team_budget(0.0001))), WIDE, search("call"))
    assert (error.status, error.code, error.headers) == (402, ExecutionCode.BUDGET_EXCEEDED, {})
    assert not vendor.ledger.calls and held(rig) == []


async def test_room_held_by_others_refuses_with_429_and_retry_after(rig: Rig, vendor: FakeVendor) -> None:
    gateway = config(**team_budget(0.004))
    now = datetime.now(UTC)
    with rig.engine.connect() as connection:
        window_ids = windows_for(connection, gateway, WIDE, now)
        reserve(connection, "other-call", window_ids, 3500, expires_at=int(now.timestamp()) + 5)
    error = await refused(rig.executor(gateway), WIDE, search("call"))
    assert (error.status, error.code) == (429, ExecutionCode.BUDGET_TEMPORARILY_RESERVED)
    assert error.retryable and "Retry-After" in error.headers
    assert not vendor.ledger.calls and held(rig) == ["held"]


async def test_an_unreachable_budget_store_refuses_with_503(rig: Rig, vendor: FakeVendor) -> None:
    gone = create_engine("sqlite:////nonexistent-folder/gateway.sqlite3")
    executor = Executor(config(), rig.pool, gone, rig.claims(), grants=lambda p: GRANTS[p.kid], prices=prices)
    error = await refused(executor, WIDE, search("call"))
    assert (error.status, error.code) == (503, ExecutionCode.BUDGET_STORE_UNAVAILABLE)
    assert not vendor.ledger.calls


async def test_the_per_call_cap_stops_a_fallback_before_it_is_sent(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.fail(503))
    executor = rig.executor(grants=lambda _: Grant(SET, max_cost_micros=1500))
    error = await refused(executor, WIDE, search("call"))
    assert error.code is ExecutionCode.PROVIDER_ERROR
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-a"]


async def test_an_admin_key_is_refused(rig: Rig, vendor: FakeVendor) -> None:
    admin = Principal(Plane.ADMIN, "kidadmin00001", None, None, "ops", frozenset())
    error = await refused(rig.executor(grants=None), admin, search("call"))
    assert (error.status, error.code) == (403, ExecutionCode.KEY_NOT_ALLOWED)


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (CredentialError("a secret is missing"), ExecutionCode.CREDENTIALS_UNAVAILABLE),
        (PoolFullError(), ExecutionCode.GATEWAY_BUSY),
        (PoolClosedError(), ExecutionCode.GATEWAY_BUSY),
    ],
)
async def test_a_pool_that_cannot_give_a_router_refuses_with_503(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch, failure: Exception, code: ExecutionCode
) -> None:
    def fail(_: object) -> None:
        raise failure

    monkeypatch.setattr(rig.pool, "_resolve", fail)
    error = await refused(rig.executor(), WIDE, search("call"))
    assert (error.status, error.code) == (503, code)
    assert not vendor.ledger.calls and held(rig) == []


async def test_a_cap_below_every_backend_is_refused_before_anything_is_held(rig: Rig, vendor: FakeVendor) -> None:
    error = await refused(rig.executor(grants=lambda _: Grant(SET, max_cost_micros=500)), WIDE, search("call"))
    assert (error.status, error.code) == (402, ExecutionCode.COST_CAP_EXCEEDED)
    assert not vendor.ledger.calls and held(rig) == []


async def test_a_library_timeout_is_a_502_and_completes_the_retry_key(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def timed_out(*_: object, **__: object) -> None:
        raise DeadlineExceededError("vendor-a", 1.0)

    monkeypatch.setattr(AsyncWebRouter, "search", timed_out)
    executor = rig.executor()
    error = await refused(executor, WIDE, search("call"), retry_key="retry-t")
    with pytest.raises(ClaimError) as again:
        await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry-t")
    assert (error.status, error.code) == (502, ExecutionCode.PROVIDER_ERROR)
    assert "vendor-a" not in error.message and again.value.code is ClaimCode.ALREADY_COMPLETED


DEAR_A: dict[PriceKey, float] = {("search", "vendor-a", None): 0.005}


def capped(rig: Rig, unpriced: str) -> Executor:
    """``vendor-a`` priced above a 0.003 per-call cap, ``vendor-b`` unpriced and run under ``unpriced``."""
    gateway = config(policy={"default": {"unpriced": unpriced}})
    snapshot = PriceSnapshot(version="dear-a", overrides=DEAR_A)
    return rig.executor(gateway, grants=lambda _: Grant(SET, max_cost_micros=3000), prices=lambda: snapshot)


@pytest.mark.parametrize("unpriced", ["flat:0.001", "unmetered"])
async def test_a_fallback_above_the_cap_is_never_sent_beside_an_unpriced_one(
    rig: Rig, vendor: FakeVendor, unpriced: str
) -> None:
    vendor.script("vendor-b", "search", Step.fail(503))
    await refused(capped(rig, unpriced), WIDE, search("call"))
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-b"]
    assert "held" not in held(rig)


@pytest.mark.parametrize("unpriced", ["flat:0.001", "unmetered"])
async def test_a_named_backend_above_the_cap_is_refused_beside_an_unpriced_policy(
    rig: Rig, vendor: FakeVendor, unpriced: str
) -> None:
    error = await refused(capped(rig, unpriced), WIDE, search("call", provider="vendor-a"))
    assert (error.status, error.code) == (402, ExecutionCode.COST_CAP_EXCEEDED)
    assert not vendor.ledger.calls and held(rig) == []
