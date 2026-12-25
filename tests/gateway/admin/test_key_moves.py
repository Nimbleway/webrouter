"""Moving a key to another team: what is refused, and when every process sees the new team."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Connection, Engine, func, update
from sqlalchemy.exc import OperationalError
from starlette.testclient import TestClient
from tests.gateway.auth.conftest import Clock, bearer

from web_router_gateway.admin import keys, moves, operations, teams
from web_router_gateway.admin.app import KEYS, build_admin_app
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.admin.team_routes import TEAMS
from web_router_gateway.auth import Authenticator, KeyCache, Plane, create_admin_key, records
from web_router_gateway.storage.models import team, virtual_key

MOVE = f"{KEYS}/deploy/team"


@pytest.fixture
def admin(engine: Engine, cache: KeyCache) -> Iterator[TestClient]:
    token = create_admin_key(engine, actor="operator").token
    with TestClient(build_admin_app(engine, cache), headers={"Authorization": bearer(token)}) as client:
        client.post(TEAMS, json={"id": "growth"})
        yield client


def _key(admin: TestClient, **body: str) -> str:
    created = admin.post(KEYS, json={"name": "deploy", **body})
    assert created.status_code == 201, created.text
    return str(created.json()["key"])


def test_a_moved_key_is_found_in_its_new_team_only(admin: TestClient) -> None:
    _key(admin, owner="ana")
    moved = admin.post(MOVE, json={"to": "growth"})
    assert moved.status_code == 200 and moved.json()["team"] == "growth" and moved.json()["owner"] == "ana"
    assert admin.get(f"{MOVE[:-5]}/usage", params={"team": "growth"}).status_code == 200
    assert admin.get(f"{MOVE[:-5]}/usage").status_code == 404


def test_a_move_is_refused_without_a_live_team_to_go_to(admin: TestClient) -> None:
    _key(admin)
    assert admin.post(MOVE, json={"to": "nobody"}).json()["error"]["code"] == "team_not_found"
    admin.post(TEAMS, json={"id": "gone"})
    admin.delete(f"{TEAMS}/gone")
    assert admin.post(MOVE, json={"to": "gone"}).json()["error"]["code"] == "team_not_found"
    same = admin.post(MOVE, json={"to": "default"})
    assert same.status_code == 422 and "already in that team" in same.text
    bad = admin.post(MOVE, json={"to": "Pasted Secret"})
    assert bad.status_code == 422 and "Pasted Secret" not in bad.text
    assert admin.post(f"{KEYS}/nobody/team", json={"to": "growth"}).status_code == 404
    assert admin.post(MOVE, json={}).status_code == 422


def test_a_key_of_a_deleted_team_cannot_move_to_be_switched_on(admin: TestClient) -> None:
    admin.post(TEAMS, json={"id": "old"})
    _key(admin, team="old")
    admin.post(f"{KEYS}/deploy/disable", params={"team": "old"})
    assert admin.delete(f"{TEAMS}/old").status_code == 204
    gone = admin.post(MOVE, params={"team": "old"}, json={"to": "growth"})
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "team_not_found"
    assert admin.post(f"{KEYS}/deploy/enable", params={"team": "growth"}).status_code == 404


@pytest.mark.parametrize("deleted", [True, False], ids=["named-after-an-admin-delete", "since-dropped-from-the-file"])
def test_a_key_moves_out_of_a_gateway_yaml_team(engine: Engine, admin: TestClient, deleted: bool) -> None:
    now = datetime.now(UTC)
    with engine.begin() as connection:  # the row a gateway.yaml team gets on its first write
        connection.execute(team.insert().values(id="search", created_at=now, deleted_at=now if deleted else None))
    keys.create_key(engine, "deploy", team="search")
    named = {"search"} if deleted else set()  # a team the file dropped is live, as the admin API never deleted it
    assert moves.move(engine, "deploy", "search", "growth", named)["team"] == "growth"


def test_a_move_is_refused_where_the_name_is_taken(admin: TestClient) -> None:
    _key(admin)
    _key(admin, team="growth")
    taken = admin.post(MOVE, json={"to": "growth"})
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "name_taken"


def test_a_service_accounts_key_stays_in_its_team(admin: TestClient) -> None:
    admin.post(f"{TEAMS}/growth/service-accounts", json={"name": "ci-bot"})
    _key(admin, team="growth", service_account="ci-bot")
    held = admin.post(MOVE, params={"team": "growth"}, json={"to": "default"})
    assert held.status_code == 409 and held.json()["error"]["code"] == "key_held_by_account"


def test_a_key_a_member_made_stays_in_its_team(engine: Engine, admin: TestClient) -> None:
    keys.create_key(engine, "deploy", team="growth", owner="ana", issued_by="ana")
    held = admin.post(MOVE, params={"team": "growth"}, json={"to": "default"})
    assert held.status_code == 409 and held.json()["error"]["code"] == "key_made_by_member"
    assert keys.find_key(engine, "deploy", "growth").team == "growth"


def test_a_move_from_a_team_the_key_has_left_is_refused(engine: Engine, admin: TestClient) -> None:
    _key(admin)
    stale = keys.find_key(engine, "deploy", "default")
    admin.post(MOVE, json={"to": "growth"})
    with pytest.raises(AdminError) as refused, engine.begin() as connection:
        keys.move_key(connection, stale, "default")
    assert refused.value.code is AdminCode.KEY_NOT_FOUND
    assert keys.find_key(engine, "deploy", "growth").team == "growth"


def test_an_enable_that_checked_the_old_team_does_not_switch_on_a_moved_key(
    engine: Engine, admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _key(admin)
    admin.post(f"{KEYS}/deploy/disable")
    checked = teams.live_team

    def then_moved(connection: Connection, team_id: str, locked: teams.Locked) -> str:
        found = checked(connection, team_id, locked)  # as a move committed after this check would leave it
        connection.execute(update(virtual_key).where(virtual_key.c.alias == "deploy").values(team="growth"))
        return found

    monkeypatch.setattr(teams, "live_team", then_moved)
    with pytest.raises(AdminError) as refused:
        operations.set_enabled(engine, "deploy", True)
    assert refused.value.code is AdminCode.KEY_NOT_FOUND
    monkeypatch.undo()
    assert admin.get(f"{KEYS}/deploy/usage", params={"team": "growth"}).json()["enabled"] is False


def test_a_move_answers_with_the_key_as_it_left_it(
    engine: Engine, admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _key(admin)
    checked = teams.live_team

    def then_disabled(connection: Connection, team_id: str, locked: teams.Locked) -> str:
        found = checked(connection, team_id, locked)  # as a disable committed after the key was read would leave it
        connection.execute(update(virtual_key).where(virtual_key.c.alias == "deploy").values(disabled_at=func.now()))
        return found

    monkeypatch.setattr(teams, "live_team", then_disabled)
    assert moves.move(engine, "deploy", "default", "growth", ())["enabled"] is False


def test_every_process_sees_the_new_team_within_a_second(admin: TestClient, cache: KeyCache, clock: Clock) -> None:
    auth = Authenticator(Plane.DATA, cache)
    token = bearer(_key(admin))
    clock.now += 1
    assert auth.authenticate(token).team == "default"
    admin.post(MOVE, json={"to": "growth"})
    assert auth.authenticate(token).team == "default"  # the version check is not due yet
    clock.now += 1
    assert auth.authenticate(token).team == "growth"


def test_without_the_version_check_a_key_keeps_its_old_team_for_up_to_30_seconds(
    admin: TestClient, cache: KeyCache, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = Authenticator(Plane.DATA, cache)
    token = bearer(_key(admin))
    clock.now += 1
    assert auth.authenticate(token).team == "default"

    def down(*_args: object) -> None:
        raise OperationalError("SELECT", {}, Exception("connection refused"))

    monkeypatch.setattr(records, "config_version", down)
    admin.post(MOVE, json={"to": "growth"})
    clock.now += 29
    assert auth.authenticate(token).team == "default"
    clock.now += 2
    assert auth.authenticate(token).team == "growth"


def test_a_move_waits_for_its_new_team_being_deleted_and_then_refuses(engine: Engine, admin: TestClient) -> None:
    _key(admin)
    refusals: list[AdminCode] = []

    def attempt() -> None:
        try:
            moves.move(engine, "deploy", "default", "growth", ())
        except AdminError as refusal:
            refusals.append(refusal.code)

    mover = threading.Thread(target=attempt)
    with engine.begin() as connection:
        teams.live_team(connection, "growth", ())  # as a delete does, before it marks the team deleted
        mover.start()
        time.sleep(0.3)
        assert mover.is_alive(), "the move did not wait for the team's row"
        connection.execute(update(team).where(team.c.id == "growth").values(deleted_at=datetime.now(UTC)))
    mover.join(5)
    assert refusals == [AdminCode.TEAM_NOT_FOUND]
