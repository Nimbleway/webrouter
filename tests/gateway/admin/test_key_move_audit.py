"""A key move in the audit log: the key, the team it moved to, and the team it left."""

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


@pytest.fixture
def key(engine: Engine) -> NewKey:
    return create_admin_key(engine, actor="dana")


@pytest.fixture
def admin(engine: Engine, cache: KeyCache, key: NewKey) -> Iterator[TestClient]:
    app = build_admin_app(engine, cache, locked_teams=frozenset({"search"}))
    with TestClient(app, headers={"Authorization": bearer(key.token)}) as client:
        client.post(TEAMS, json={"id": "growth"})
        yield client


def _short(row: dict[str, Any]) -> tuple[Any, ...]:
    return row["action"], row["team"], row["target"], row["outcome"]


def test_a_move_is_recorded_with_the_team_it_left(admin: TestClient, engine: Engine, key: NewKey) -> None:
    made = admin.post(KEYS, json={"name": "ci"}).json()
    assert admin.post(f"{KEYS}/ci/team", json={"to": "growth"}).status_code == 200
    row = audit_rows(engine)[-1]
    assert _short(row) == ("key.move", "growth", "ci", "done")
    assert row["target_key_id"] == made["kid"] and row["delta"] == {"team": "default"}
    assert (row["actor_kind"], row["actor_key_id"]) == ("admin", key.kid)


def test_a_refused_move_records_only_a_destination_that_exists(admin: TestClient, engine: Engine) -> None:
    admin.post(KEYS, json={"name": "ci"})
    admin.post(KEYS, json={"name": "ci", "team": "growth"})
    admin.post(f"{TEAMS}/growth/service-accounts", json={"name": "bot"})
    admin.post(KEYS, json={"name": "bot", "team": "growth", "service_account": "bot"})
    admin.post(f"{KEYS}/ci/team", json={"to": "nowhere"})
    admin.post(f"{KEYS}/ci/team", json={"to": "growth"})
    admin.post(f"{KEYS}/bot/team", params={"team": "growth"}, json={"to": "search"})  # gateway.yaml's, no row
    admin.post(TEAMS, json={"id": "old"})
    admin.post(KEYS, json={"name": "old-ci", "team": "old"})
    admin.post(f"{KEYS}/old-ci/disable", params={"team": "old"})
    admin.delete(f"{TEAMS}/old")
    admin.post(f"{KEYS}/old-ci/team", params={"team": "old"}, json={"to": "growth"})  # its own team is deleted
    refused = [row for row in audit_rows(engine) if row["action"] == "key.move"]
    assert [_short(row) for row in refused] == [
        ("key.move", None, None, "team_not_found"),
        ("key.move", "growth", None, "name_taken"),
        ("key.move", "search", None, "key_held_by_account"),
        ("key.move", "growth", None, "team_not_found"),
    ]
    assert [(row["target_key_id"], row["delta"]) for row in refused] == [(None, {})] * 4


def test_a_cli_move_is_recorded_as_the_operator(cli: Cli) -> None:
    cli("admin", "teams", "create", "growth")
    cli("admin", "keys", "create", "ci")
    cli("admin", "keys", "move", "ci", "--to", "growth")
    with cli.store() as store:
        row = audit_rows(store.engine)[-1]
    assert _short(row) == ("key.move", "growth", "ci", "done") and row["delta"] == {"team": "default"}
    assert (row["actor_kind"], row["actor_name"]) == ("cli", "operator")
