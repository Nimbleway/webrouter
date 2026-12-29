"""Every admin change leaves one audit row, over REST and the CLI alike, and so does every refused attempt."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine
from starlette.testclient import TestClient
from tests.gateway.admin.audit_rows import audit_rows
from tests.gateway.admin.conftest import Cli
from tests.gateway.auth.conftest import bearer

from web_router_gateway.admin.app import KEYS, build_admin_app
from web_router_gateway.admin.team_routes import TEAMS
from web_router_gateway.auth import KeyCache, create_admin_key
from web_router_gateway.auth.keys import NewKey

PASTED = "wrk_Pasted-Secret"  # not a valid name, like any real key


@pytest.fixture
def key(engine: Engine) -> NewKey:
    return create_admin_key(engine, actor="dana")


@pytest.fixture
def admin(engine: Engine, cache: KeyCache, key: NewKey) -> Iterator[TestClient]:
    app = build_admin_app(engine, cache, locked_teams=frozenset({"search"}))
    with TestClient(app, headers={"Authorization": bearer(key.token)}) as client:
        yield client


def _short(row: dict[str, Any]) -> tuple[Any, ...]:
    return row["action"], row["team"], row["target"], row["outcome"]


def test_each_rest_change_is_recorded_under_the_calling_key(admin: TestClient, engine: Engine, key: NewKey) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    admin.post(f"{TEAMS}/growth/members", json={"member": "ana"})
    admin.delete(f"{TEAMS}/growth/members/ana")
    budget = {"period": "day", "limit_usd": "5"}
    asked = {"name": "ci", "team": "growth", "owner": "ana", "budgets": [budget]}
    made = admin.post(KEYS, json={**asked, "allowed_cidrs": ["10.0.0.5/8", "10.0.0.0/0008"]}).json()
    admin.put(f"{KEYS}/ci/budgets/day?team=growth", json={"limit_usd": "50." + "0" * 9000})
    admin.delete(f"{KEYS}/ci/budgets/day?team=growth")
    admin.post(f"{KEYS}/ci/disable?team=growth")
    admin.post(f"{KEYS}/ci/enable?team=growth")
    admin.post(f"{KEYS}/ci/disable?team=growth")
    admin.delete(f"{TEAMS}/growth")
    rows = audit_rows(engine)
    on_key = ("growth", "ci", "done")
    assert [_short(row) for row in rows] == [
        ("team.create", "growth", None, "done"),
        ("member.add", "growth", "ana", "done"),
        ("member.remove", "growth", "ana", "done"),
        ("key.create", *on_key),
        ("key.budget", *on_key),
        ("key.budget", *on_key),
        ("key.disable", *on_key),
        ("key.enable", *on_key),
        ("key.disable", *on_key),
        ("team.delete", "growth", None, "done"),
    ]
    assert {(row["actor_kind"], row["actor_key_id"], row["actor_name"]) for row in rows} == {("admin", key.kid, "dana")}
    limits = [{"period": "day", "limit_micros": 5_000_000, "hard": True}]
    ranges = ["10.0.0.0/8"]
    assert rows[3]["delta"] == {"owner": "ana", "service_account": None, "allowed_cidrs": ranges, "limits": limits}
    assert rows[4]["delta"] == {"period": "day", "limit_micros": 50_000_000, "hard": None}
    assert rows[5]["delta"] == {"period": "day", "limit_micros": None, "hard": None}
    assert [row["target_key_id"] for row in rows] == [None] * 3 + [made["key"].split("_")[1]] * 6 + [None]
    assert made["key"] not in str(rows)


def test_a_refused_attempt_is_recorded_with_the_code_the_caller_got(admin: TestClient, engine: Engine) -> None:
    admin.post(KEYS, json={"name": "ci"})
    refused = [
        (admin.delete(f"{TEAMS}/default"), ("team.delete", "default", None)),
        (admin.post(KEYS, json={"name": "ci"}), ("key.create", "default", "ci")),
        (admin.put(f"{KEYS}/ci/budgets/day", json={"limit_usd": "-1"}), ("key.budget", "default", "ci")),
    ]
    expected = [(*attempt, answer.json()["error"]["code"]) for answer, attempt in refused]
    assert [_short(row) for row in audit_rows(engine)[1:]] == expected
    assert [code for *_, code in expected] == ["team_locked", "name_taken", "invalid_request"]


def test_a_refused_change_names_a_team_only_the_file_defines(admin: TestClient, engine: Engine) -> None:
    admin.post(TEAMS, json={"id": "search"})
    admin.delete(f"{TEAMS}/search")
    assert [_short(row) for row in audit_rows(engine)] == [
        ("team.create", "search", None, "team_locked"),
        ("team.delete", "search", None, "team_locked"),
    ]


def test_service_account_changes_are_recorded(admin: TestClient, engine: Engine) -> None:
    accounts = f"{TEAMS}/default/service-accounts"
    admin.post(accounts, json={"name": "ci-bot"})
    admin.post(KEYS, json={"name": "deploy", "service_account": "ci-bot"})
    admin.post(f"{accounts}/ci-bot/revoke")
    admin.post(f"{accounts}/ci-bot/revoke")
    rows = audit_rows(engine)
    assert [_short(row) for row in rows] == [
        ("service_account.create", "default", "ci-bot", "done"),
        ("key.create", "default", "deploy", "done"),
        ("service_account.revoke", "default", "ci-bot", "done"),
        ("service_account.revoke", "default", None, "service_account_not_found"),
    ]
    assert rows[1]["delta"]["service_account"] == "ci-bot"


def test_issuing_and_revoking_a_member_credential_records_its_terms_and_never_its_secret(
    admin: TestClient, engine: Engine
) -> None:
    credential = f"{TEAMS}/default/member-credentials/ana"
    terms = {"budget": {"period": "month", "limit_usd": "50"}, "max_keys": 3, "expires_in_days": 7}
    admin.post(credential, json=terms)
    admin.post(f"{TEAMS}/default/members", json={"member": "ana"})
    issued = admin.post(credential, json=terms).json()
    admin.delete(credential)
    admin.delete(credential)
    refused, _, *rows = audit_rows(engine)
    assert [_short(row) for row in (refused, *rows)] == [
        ("member_credential.issue", "default", None, "member_not_found"),
        ("member_credential.issue", "default", "ana", "done"),
        ("member_credential.revoke", "default", "ana", "done"),
        ("member_credential.revoke", "default", None, "key_not_found"),
    ]
    assert rows[0]["delta"] == {"period": "month", "limit_micros": 50_000_000, "max_keys": 3, "days": 7}
    assert issued["key"].split("_")[2] not in str(rows)


def test_a_refused_attempt_keeps_nothing_the_database_does_not_hold(admin: TestClient, engine: Engine) -> None:
    admin.post(TEAMS, json={"id": PASTED})
    admin.post(f"{TEAMS}/{PASTED}/members", json={"member": PASTED})
    admin.delete(f"{TEAMS}/default/members/{PASTED}")
    admin.post(KEYS, json={"name": PASTED, "owner": PASTED})
    admin.post(f"{KEYS}/{PASTED}/disable?team={PASTED}")
    admin.put(f"{KEYS}/{PASTED}/budgets/{PASTED}", json={"limit_usd": PASTED})
    rows = audit_rows(engine)
    assert len(rows) == 6 and "done" not in {row["outcome"] for row in rows}
    assert PASTED not in str(rows)


def test_a_name_taken_in_another_team_is_not_recorded_as_the_target(admin: TestClient, engine: Engine) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    admin.post(KEYS, json={"name": "ci"})
    assert admin.post(f"{KEYS}/ci/disable?team=growth").status_code == 404
    assert _short(audit_rows(engine)[-1]) == ("key.disable", "growth", None, "key_not_found")


def test_each_cli_change_is_recorded_as_the_operator(cli: Cli) -> None:
    _, token, _ = cli("admin", "bootstrap", "--actor", "dana")
    kid = token.strip().removeprefix("wra_")[:12]
    cli("admin", "revoke", kid)
    cli("admin", "teams", "create", "growth")
    cli("admin", "teams", "add-member", "growth", "ana")
    cli("admin", "teams", "remove-member", "growth", "ana")
    cli("admin", "service-accounts", "create", "growth", "ci-bot")
    cli("admin", "service-accounts", "revoke", "growth", "ci-bot")
    cli("admin", "keys", "create", "ci", "--team", "growth")
    cli("admin", "keys", "budget", "ci", "--team", "growth", "--period", "day", "--limit", "5")
    cli("admin", "keys", "disable", "ci", "--team", "growth")
    cli("admin", "keys", "enable", "ci", "--team", "growth")
    assert cli("admin", "teams", "delete", "growth")[0] == 1  # the key is enabled
    cli("admin", "timezone", "Asia/Tokyo")
    cli("admin", "timezone", "Nowhere/Else")
    cli("admin", "timezone")  # a read
    with cli.store() as store:
        rows = audit_rows(store.engine)
    assert [_short(row) for row in rows] == [
        ("admin_key.create", None, kid, "done"),
        ("admin_key.revoke", None, kid, "done"),
        ("team.create", "growth", None, "done"),
        ("member.add", "growth", "ana", "done"),
        ("member.remove", "growth", "ana", "done"),
        ("service_account.create", "growth", "ci-bot", "done"),
        ("service_account.revoke", "growth", "ci-bot", "done"),
        *((f"key.{verb}", "growth", "ci", "done") for verb in ("create", "budget", "disable", "enable")),
        ("team.delete", "growth", None, "team_in_use"),
        ("timezone.set", None, None, "done"),
        ("timezone.set", None, None, "invalid_request"),
    ]
    assert [row["delta"] for row in rows[-2:]] == [{"zone": "Asia/Tokyo"}, {}]
    assert {(row["actor_kind"], row["actor_key_id"], row["actor_name"]) for row in rows} == {("cli", None, "operator")}
    assert rows[0]["delta"] == {"actor": "dana", "recover": False}
    assert token.strip() not in str(rows)


def test_a_masked_value_after_a_character_json_escapes_still_decodes(
    engine: Engine, admin: TestClient, key: NewKey
) -> None:
    assert admin.post(KEYS, json={"name": "ci", "owner": "\n" + key.token[17:]}).status_code == 201
    (row,) = audit_rows(engine)
    assert row["delta"]["owner"] == "\n***"
