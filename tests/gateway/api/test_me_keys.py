"""``/v1/me/keys``: a member manages the keys they made, and sees nothing of anyone else's."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.admin.audit_rows import audit_rows
from tests.gateway.api.conftest import TEAM, Rig
from tests.gateway.api.test_me import ME, SEARCH, _me
from tests.gateway.api.test_refusals import refusal
from tests.gateway.execution.conftest import config
from web_router_gateway.admin import members, teams
from web_router_gateway.admin.keys import create_key
from web_router_gateway.api import constants as c
from web_router_gateway.api import me_keys, openapi_document
from web_router_gateway.api.me_keys import ME_KEYS_PATH as KEYS
from web_router_gateway.auth import create_admin_key, create_virtual_key

OTHER_TEAM = "sales"
LOCKED = (TEAM, OTHER_TEAM)


def credential(rig: Rig, member: str = "ana", team: str = TEAM, max_keys: int = 2, usd: str = "0.0015") -> str:
    teams.add_member(rig.engine, team, member, LOCKED)
    token, _ = members.issue(rig.engine, team, member, period="day", limit_usd=usd, max_keys=max_keys, locked=LOCKED)
    return token


def names(listed: httpx.Response) -> list[str]:
    assert listed.status_code == 200 and listed.headers["cache-control"] == "no-store"
    return [key["name"] for key in listed.json()["keys"]]


async def test_a_member_makes_uses_lists_and_deletes_a_key(rig: Rig, vendor: FakeVendor) -> None:
    app = rig.app()
    vendor.script("vendor-a", "search", Step.ok(0.001))
    async with rig.client(app, credential(rig)) as member:
        made = await member.post(KEYS, json={"name": "laptop"})
        assert made.status_code == 201 and made.headers["cache-control"] == "no-store"
        assert set(made.json()) == {"key", "kid", "name"} and len(made.headers["x-webrouter-request-id"]) == 32
        async with rig.client(app, made.json()["key"]) as own:
            identity = {"kid": made.json()["kid"], "name": "laptop", "team": TEAM, "owner": "ana"}
            assert (await own.get(ME)).json()["key"] == identity
            assert (await own.post("/v1/search", json=SEARCH)).status_code == 200
            refusal(await own.post("/v1/search", json=SEARCH), 402, "budget_exceeded")
        listed = await member.get(KEYS)
        assert listed.json()["keys"] == [{"kid": made.json()["kid"], "name": "laptop"}]
        assert (listed.json()["max_keys"], listed.json()["budget"]["spent_micros"]) == (2, 1000)
        assert made.json()["key"] not in listed.text  # the secret is shown once
        assert (await member.delete(f"{KEYS}/laptop")).status_code == 204
        assert names(await member.get(KEYS)) == []
        async with rig.client(rig.app(), made.json()["key"]) as own:
            refusal(await own.get(ME), 401, "key_disabled")
        refusal(await member.delete(f"{KEYS}/laptop"), 404, "key_not_found")
        refusal(await member.post(KEYS, json={"name": "laptop"}), 409, "name_taken")


async def test_the_key_limit_counts_enabled_keys_the_member_made(rig: Rig) -> None:
    create_key(rig.engine, "admin-made", team=TEAM, owner="ana")
    async with rig.client(rig.app(), credential(rig, max_keys=1)) as member:
        assert (await member.post(KEYS, json={"name": "first"})).status_code == 201
        refusal(await member.post(KEYS, json={"name": "second"}), 409, "key_limit_reached")
        await member.delete(f"{KEYS}/first")
        assert (await member.post(KEYS, json={"name": "second"})).status_code == 201


async def test_what_a_member_does_is_recorded_under_their_credential(rig: Rig) -> None:
    token = credential(rig)
    async with rig.client(rig.app(), token) as member:
        made = (await member.post(KEYS, json={"name": "ci"})).json()
        await member.post(KEYS, json={"name": "ci"})
        await member.delete(f"{KEYS}/ci")
        await member.delete(f"{KEYS}/ci")
    rows = audit_rows(rig.engine)
    assert [(row["action"], row["outcome"]) for row in rows] == [
        ("key.create", "done"),
        ("key.create", "name_taken"),
        ("key.disable", "done"),
        ("key.disable", "key_not_found"),
    ]
    who = ("member", token.split("_")[1], "ana", TEAM)
    assert {tuple(row[f"actor_{part}"] for part in ("kind", "key_id", "name", "team")) for row in rows} == {who}
    assert {(row["team"], row["target"], row["target_key_id"]) for row in rows} == {(TEAM, "ci", made["kid"])}
    assert not any(secret.split("_")[2] in str(rows) for secret in (token, made["key"]))


async def test_a_member_reaches_no_key_but_the_ones_they_made(rig: Rig) -> None:
    app = rig.app()
    create_key(rig.engine, "admin-made", team=TEAM, owner="ana")
    async with (
        rig.client(app, credential(rig)) as ana,
        rig.client(app, credential(rig, "bob")) as teammate,
        rig.client(app, credential(rig, "ana", OTHER_TEAM)) as namesake,
    ):
        for member, name in ((teammate, "bobs"), (namesake, "elsewhere")):
            assert (await member.post(KEYS, json={"name": name})).status_code == 201
        assert names(await ana.get(KEYS)) == []
        unknown = refusal(await ana.delete(f"{KEYS}/no-such-key"), 404, "key_not_found")["message"]
        for name in ("admin-made", "bobs", "elsewhere"):
            assert refusal(await ana.delete(f"{KEYS}/{name}"), 404, "key_not_found")["message"] == unknown
        assert names(await teammate.get(KEYS)) == ["bobs"] and names(await namesake.get(KEYS)) == ["elsewhere"]


@pytest.mark.parametrize("body", [{}, {"name": "Not A Name"}, {"name": "ci", "team": OTHER_TEAM}])
async def test_a_member_names_a_key_and_nothing_else(rig: Rig, body: dict[str, Any]) -> None:
    async with rig.client(rig.app(), credential(rig)) as member:
        refusal(await member.post(KEYS, json=body), 400, "invalid_request")
        assert names(await member.get(KEYS)) == []


async def test_each_route_takes_only_its_own_kind_of_key(rig: Rig) -> None:
    """Every documented route, and ``/mcp``, with a well-formed key of each other kind."""
    data = create_virtual_key(rig.engine, team=TEAM).token
    admin = create_admin_key(rig.engine, actor="operator").token
    routes = [(method, path) for path, methods in openapi_document()["paths"].items() for method in methods]
    app = rig.app()
    async with (
        rig.client(app, credential(rig)) as member,
        rig.client(app, data) as keyed,
        rig.client(app, admin) as ops,
    ):
        for method, path in [*routes, ("post", "/mcp")]:
            wrong = keyed if path.startswith(KEYS) else member
            for client in (wrong, ops):
                refusal(await client.request(method, path.replace("{name}", "ci")), 401, "invalid_key")
        assert names(await member.get(KEYS)) == []


async def test_other_paths_and_methods_under_it_are_refused(rig: Rig) -> None:
    async with rig.client(rig.app(), credential(rig)) as member:
        refusal(await member.put(KEYS), 405, "http_method_not_supported")
        refusal(await member.get(f"{KEYS}/ci/secret"), 404, "route_not_found")
        refusal(await member.delete(f"{KEYS}/%00"), 400, "invalid_request")


def _another_day(rig: Rig) -> Any:
    """A Gateway whose budget time zone is on another day than UTC now."""
    zone = "Pacific/Kiritimati" if datetime.now(UTC).hour >= 10 else "Etc/GMT+12"
    return rig.app(config(budgets={"timezone": zone}))


async def test_a_key_reads_when_its_members_budget_refuses_every_call(rig: Rig, vendor: FakeVendor) -> None:
    app = _another_day(rig)
    vendor.script("vendor-a", "search", Step.ok(0.001))
    credential(rig, team=OTHER_TEAM)  # the same name in another team has a budget of its own
    async with rig.client(app, credential(rig, usd="0.001")) as member:
        spender, idle = [(await member.post(KEYS, json={"name": name})).json()["key"] for name in ("one", "two")]
    assert (await _me(rig, idle, app))["member_budget_used_up"] is False
    async with rig.client(app, spender) as client:
        assert (await client.post("/v1/search", json=SEARCH)).status_code == 200
    assert (await _me(rig, idle, app))["member_budget_used_up"] is True
    assert (await _me(rig, idle))["member_budget_used_up"] is False  # in UTC it is another day
    admin_made = create_key(rig.engine, "admin-made", team=TEAM, owner="ana").token
    assert (await _me(rig, admin_made, app))["member_budget_used_up"] is None


async def test_the_budget_follows_the_budget_time_zone(rig: Rig, vendor: FakeVendor) -> None:
    app = _another_day(rig)
    vendor.script("vendor-a", "search", Step.ok(0.001))
    async with rig.client(app, credential(rig)) as member:
        made = await member.post(KEYS, json={"name": "laptop"})
        async with rig.client(app, made.json()["key"]) as own:
            assert (await own.post("/v1/search", json=SEARCH)).status_code == 200
        assert (await member.get(KEYS)).json()["budget"]["spent_micros"] == 1000
        async with rig.client(rig.app(), credential(rig)) as in_utc:
            assert (await in_utc.get(KEYS)).json()["budget"]["spent_micros"] == 0


async def test_a_deleted_team_takes_keys_only_while_gateway_yaml_names_it(rig: Rig) -> None:
    teams.create_team(rig.engine, OTHER_TEAM, ())
    teams.delete_team(rig.engine, OTHER_TEAM, ())
    token = credential(rig, team=OTHER_TEAM)
    async with rig.client(rig.app(config(teams=[{"id": OTHER_TEAM}])), token) as member:
        assert (await member.post(KEYS, json={"name": "ci"})).status_code == 201
    async with rig.client(rig.app(), token) as member:
        refusal(await member.post(KEYS, json={"name": "second"}), 404, "team_not_found")


async def test_it_takes_a_slot_of_the_credentials_rate_limit(rig: Rig) -> None:
    async with rig.client(rig.app(config(limits={"key": {"rpm": 1}})), credential(rig)) as member:
        assert (await member.get(KEYS)).status_code == 200
        refusal(await member.post(KEYS, json={"name": "ci"}), 429, "rate_limited")


async def test_a_stop_says_a_change_may_have_been_made(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    async def cut_off(*_: object) -> None:
        raise asyncio.CancelledError(c.CUT_OFF_AT_STOP)

    monkeypatch.setattr(me_keys, "run_in_threadpool", cut_off)
    async with rig.client(rig.app(), credential(rig)) as member:
        stopped = refusal(await member.post(KEYS, json={"name": "ci"}), 503, "gateway_stopping")
    assert stopped["message"] == c.MSG_STOPPING_KEYS
