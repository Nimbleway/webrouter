"""Budget, limit, store and retry-key refusals over REST: 402, a retryable 429 with Retry-After, 503, 409 and 422."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import create_engine

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.api.conftest import TEAM, Rig, config, team_budget
from tests.gateway.api.test_refusals import refusal
from web_router_gateway.auth import Plane, Principal, parse
from web_router_gateway.budgets import reserve
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution.windows import windows_for

KEY = {"Idempotency-Key": "retry-1"}


async def test_a_spent_budget_is_refused_with_402(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(config(**team_budget(0.0001)))) as client:
        response = await client.post("/v1/search", json={"query": "q"})
    refusal(response, 402, "budget_exceeded")
    assert "retry-after" not in response.headers and not vendor.ledger.calls


def held_elsewhere(rig: Rig, gateway: GatewayConfig, micros: int) -> None:
    """Another call holds ``micros`` of the team's budget for the next minute."""
    now = datetime.now(UTC)
    principal = Principal(Plane.DATA, parse(rig.token).kid, TEAM, None, None, frozenset())
    with rig.engine.connect() as connection:
        window_ids = windows_for(connection, gateway, principal, now)
        reserve(connection, "other-call", window_ids, micros, expires_at=int(now.timestamp()) + 60)


async def test_room_held_by_another_call_is_a_retryable_429(rig: Rig, vendor: FakeVendor) -> None:
    gateway = config(**team_budget(0.004))
    held_elsewhere(rig, gateway, 3500)
    async with rig.client(rig.app(gateway)) as client:
        response = await client.post("/v1/search", json={"query": "q"})
    error = refusal(response, 429, "budget_temporarily_reserved")
    assert int(response.headers["retry-after"]) >= 1 and error["details"]["retryable"] is True
    assert not vendor.ledger.calls


async def test_a_fallback_refused_after_an_attempt_was_sent_is_not_retryable(rig: Rig, vendor: FakeVendor) -> None:
    """A retry would send and bill the first attempt again, so nothing invites one."""
    gateway = config(**team_budget(0.004))
    held_elsewhere(rig, gateway, 2500)  # room for vendor-a's attempt, not for vendor-b's after it
    vendor.script("vendor-a", "search", Step.fail(503))
    async with rig.client(rig.app(gateway)) as client:
        response = await client.post("/v1/search", json={"query": "q"})
    error = refusal(response, 429, "budget_temporarily_reserved")
    assert "retry-after" not in response.headers and "retryable" not in error["details"]
    assert "earlier attempts were sent" in error["message"]
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-a"]


async def test_an_unreachable_store_is_a_retryable_503(rig: Rig, vendor: FakeVendor) -> None:
    gone = create_engine("sqlite:////nonexistent-folder/gateway.sqlite3")
    async with rig.client(rig.app(engine=gone)) as client:
        response = await client.post("/v1/search", json={"query": "q"})
    refusal(response, 503, "budget_store_unavailable")
    assert response.headers["retry-after"] == "1" and not vendor.ledger.calls


async def test_a_retry_with_the_same_key_is_not_run_twice(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    first = await client.post("/v1/search", json={"query": "q"}, headers=KEY)
    again = await client.post("/v1/search", json={"query": "q"}, headers=KEY)
    assert first.status_code == 200
    error = refusal(again, 409, "already_completed")
    original = first.headers["x-webrouter-request-id"]
    assert error["details"]["status_url"] == f"/v1/requests/{original}"
    assert "retry-after" not in again.headers and len(vendor.ledger.calls) == 1
    status = await client.get(error["details"]["status_url"])
    assert status.status_code == 200 and status.json()["state"] == "completed"


@pytest.mark.parametrize("other", [{"query": "other"}, {"query": "q", "include_raw": True}])
async def test_a_retry_key_reused_with_other_inputs_is_a_conflict(
    client: httpx.AsyncClient, vendor: FakeVendor, other: dict[str, object]
) -> None:
    await client.post("/v1/search", json={"query": "q"}, headers=KEY)
    refusal(await client.post("/v1/search", json=other, headers=KEY), 422, "idempotency_conflict")
    assert len(vendor.ledger.calls) == 1


async def test_a_malformed_retry_key_is_refused(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    response = await client.post("/v1/search", json={"query": "q"}, headers={"Idempotency-Key": "x" * 300})
    refusal(response, 400, "invalid_request")
    assert not vendor.ledger.calls


async def test_a_call_past_the_key_rate_is_a_429_before_any_provider(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(config(limits={"key": {"rpm": 1}}))) as client:
        first = await client.post("/v1/search", json={"query": "q"})
        second = await client.post("/v1/search", json={"query": "q"})
    error = refusal(second, 429, "rate_limited")
    assert first.status_code == 200 and int(second.headers["retry-after"]) >= 1
    assert error["details"]["scope"] == "key" and len(vendor.ledger.calls) == 1
