"""``GET /v1/me``: the calling key's own identity, permissions and budgets, and nothing of any other key."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import update

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.api.conftest import HOLDS_A, Rig
from tests.gateway.api.test_refusals import refusal
from tests.gateway.execution.conftest import SET, config
from tests.gateway.isolation.accounts import keys
from web_router_gateway.admin import budgets
from web_router_gateway.admin.keys import DEFAULT_TEAM, create_key
from web_router_gateway.admin.operations import set_timezone
from web_router_gateway.admin.views import budget_view
from web_router_gateway.execution import Grant
from web_router_gateway.storage.models import virtual_key

ME = "/v1/me"
SEARCH = {"query": "books", "vendor": "vendor-a"}
OWN_TEAM = config(teams=[{"id": DEFAULT_TEAM}])
"""A Gateway that knows the admin's team, so its keys' calls are metered."""


def _key(rig: Rig, name: str, owner: str | None = None) -> tuple[str, str]:
    new = create_key(rig.engine, name, owner=owner)
    budgets.set_budget(rig.engine, new.kid, "day", 1_000_000, hard=True)
    return new.kid, new.token


async def _me(rig: Rig, token: str, app: Any = None, **params: str) -> dict[str, Any]:
    async with rig.client(app or rig.app(), token) as client:
        response = await client.get(ME, params=params)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert len(response.headers["x-webrouter-request-id"]) == 32
    body: dict[str, Any] = response.json()
    return body


async def test_a_key_reads_its_own_identity_and_spend(rig: Rig, vendor: FakeVendor) -> None:
    kid, token = _key(rig, "ci-bot", owner="data-team")
    vendor.script("vendor-a", "search", Step.ok(0.001))
    async with rig.client(rig.app(OWN_TEAM), token) as client:
        assert (await client.post("/v1/search", json=SEARCH)).status_code == 200
    body = await _me(rig, token)
    named = {"kid": kid, "name": "ci-bot", "team": "default", "owner": "data-team", "service_account": None}
    assert body["key"] == named
    bot = create_key(rig.engine, "nightly", service_account="ci").token
    assert (await _me(rig, bot))["key"]["service_account"] == "ci"
    assert body["budgets"] == [budget_view(one) for one in budgets.read_usage(rig.engine, kid)]
    assert body["budgets"][0]["spent_micros"] == 1000 and body["budgets"][0]["remaining_micros"] == 999_000


async def test_a_key_never_sees_another_key(rig: Rig, vendor: FakeVendor) -> None:
    mine, token = _key(rig, "mine")
    theirs, other = _key(rig, "theirs")
    vendor.script("vendor-a", "search", Step.ok(0.001))
    async with rig.client(rig.app(OWN_TEAM), other) as client:
        assert (await client.post("/v1/search", json=SEARCH)).status_code == 200
    for params in ({}, {"kid": theirs}, {"name": "theirs"}):
        body = await _me(rig, token, **params)
        assert body["key"]["kid"] == mine and theirs not in str(body) and "theirs" not in str(body)
        assert body["budgets"][0]["spent_micros"] == 0
    assert budgets.read_usage(rig.engine, theirs)[0].spent_micros == 1000
    async with rig.client(rig.app(), token) as client:
        refusal(await client.get(f"{ME}/{theirs}"), 404, "route_not_found")


async def test_no_credential_reaches_the_answer(rig: Rig, vendor: FakeVendor) -> None:
    _, token = _key(rig, "ci-bot")
    text = str(await _me(rig, token))
    assert SET not in text and not any(secret in text for secret in keys(SET, 1).values())


async def test_capabilities_follow_the_grant_and_policy(rig: Rig) -> None:
    _, token = _key(rig, "ci-bot")
    named = frozenset({"vendor-b", "vendor-a", "search:exa", "liteparse", "auto", "max"})
    capped = Grant(SET, frozenset({"search"}), named, 5000)
    gateway = config(policy={"default": {"unpriced": "unmetered"}})
    body = await _me(rig, token, rig.app(gateway, grants=lambda _: capped))
    assert body["capabilities"] == {
        "methods": ["search"],
        "backends": ["vendor-a", "vendor-b"],
        "max_cost_per_call_micros": 5000,
        "max_cost_per_call_usd": "$0.005",
        "unpriced": "unmetered",
    }
    every = (await _me(rig, token, rig.app(grants=lambda _: Grant(SET))))["capabilities"]
    assert (
        every["methods"] == ["search", "extract", "answer", "live_data"]
        and every["backends"] is None
        and every["unpriced"] == "deny"
    )
    assert every["max_cost_per_call_usd"] is None
    only_runs = Grant(SET, frozenset({"live_data"}))
    assert (await _me(rig, token, rig.app(grants=lambda _: only_runs)))["capabilities"]["methods"] == ["live_data"]


async def test_null_backends_leaves_backends_unnarrowed_not_all_configured(rig: Rig, held_pool: Any) -> None:
    app = rig.app(config(**HOLDS_A), pool=held_pool)
    assert (await _me(rig, rig.token, app))["capabilities"]["backends"] is None
    async with rig.client(app) as client:
        refusal(await client.post("/v1/search", json={**SEARCH, "vendor": "vendor-b"}), 422, "no_backend_configured")


async def test_a_team_without_credentials_is_refused_as_a_call_would_be(rig: Rig) -> None:
    _, token = _key(rig, "ci-bot")
    async with rig.client(rig.app(config(), grants=None), token) as client:
        refusal(await client.get(ME), 503, "credentials_unavailable")
        refusal(await client.post(ME), 405, "http_method_not_supported")


async def test_a_key_with_no_budget_reads_an_empty_list(rig: Rig) -> None:
    assert (await _me(rig, rig.token))["budgets"] == []


async def test_a_key_deleted_since_it_was_cached_is_refused(rig: Rig) -> None:
    kid, token = _key(rig, "ci-bot")
    app = rig.app()
    async with rig.client(app, token) as client:
        assert (await client.get(ME)).status_code == 200
        with rig.engine.begin() as connection:
            connection.execute(update(virtual_key).where(virtual_key.c.kid == kid).values(deleted_at=datetime.now(UTC)))
        refusal(await client.get(ME), 401, "invalid_key")


async def test_a_read_without_a_key_is_refused(rig: Rig) -> None:
    async with rig.client(rig.app()) as client:
        client.headers.pop("Authorization")
        refusal(await client.get(ME), 401, "invalid_key")


async def test_a_read_takes_a_slot_of_the_keys_rate_limit_as_a_call_does(rig: Rig, vendor: FakeVendor) -> None:
    one_a_minute = config(limits={"key": {"rpm": 1}})
    async with rig.client(rig.app(one_a_minute)) as client:
        assert (await client.get(ME)).status_code == 200
        refusal(await client.get(ME), 429, "rate_limited")
        refusal(await client.post("/v1/search", json=SEARCH), 429, "rate_limited")
    vendor.script("vendor-a", "search", Step.ok(0.001))
    async with rig.client(rig.app(one_a_minute)) as client:
        assert (await client.post("/v1/search", json=SEARCH)).status_code == 200
        refusal(await client.get(ME), 429, "rate_limited")


@pytest.mark.parametrize("stored", [False, True])
async def test_budget_periods_follow_the_gateways_time_zone(rig: Rig, stored: bool) -> None:
    kid, token = _key(rig, "ci-bot")
    zone = "Pacific/Kiritimati"
    if stored:
        set_timezone(rig.engine, zone, None)
    body = await _me(rig, token, rig.app(config() if stored else config(budgets={"timezone": zone})))
    assert body["budgets"] == [budget_view(one) for one in budgets.read_usage(rig.engine, kid, timezone=zone)]
    assert body["budgets"][0]["period_start"].endswith("+14:00")
