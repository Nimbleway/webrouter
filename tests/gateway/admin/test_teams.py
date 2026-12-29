"""Teams and members over the admin REST API: lifecycle, locked gateway.yaml teams, and keys bound to one team."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, event, select
from starlette.testclient import TestClient
from tests.gateway.auth.conftest import bearer

from web_router_gateway.admin import keys, operations, teams
from web_router_gateway.admin.app import KEYS, build_admin_app
from web_router_gateway.admin.keys import MAX_OWNER
from web_router_gateway.admin.team_routes import TEAMS
from web_router_gateway.auth import Authenticator, KeyCache, create_admin_key, create_virtual_key
from web_router_gateway.storage.models import team as team_table


@pytest.fixture
def admin(engine: Engine, cache: KeyCache) -> Iterator[TestClient]:
    token = create_admin_key(engine, actor="operator").token
    app = build_admin_app(engine, cache, locked_teams=frozenset({"search"}))
    with TestClient(app, headers={"Authorization": bearer(token)}) as client:
        yield client


def test_a_team_is_created_listed_shown_and_deleted(admin: TestClient) -> None:
    assert admin.post(TEAMS, json={"id": "growth"}).status_code == 201
    listed = {team["id"]: team["locked"] for team in admin.get(TEAMS).json()["items"]}
    assert listed == {"default": False, "growth": False, "search": True}
    assert admin.get(f"{TEAMS}/growth").json() == {
        "id": "growth",
        "locked": False,
        "members": [],
    }
    assert admin.delete(f"{TEAMS}/growth").status_code == 204
    assert admin.get(f"{TEAMS}/growth").status_code == 404
    assert admin.post(TEAMS, json={"id": "growth"}).json()["error"]["code"] == "name_taken"


@pytest.mark.parametrize("team", ["search", "default"])
def test_a_locked_or_default_team_cannot_be_deleted(admin: TestClient, team: str) -> None:
    assert admin.delete(f"{TEAMS}/{team}").status_code == 409


def test_a_team_gateway_yaml_sets_cannot_be_created_here(admin: TestClient) -> None:
    refused = admin.post(TEAMS, json={"id": "search"})
    assert refused.status_code == 409 and "gateway.yaml" in refused.json()["error"]["message"]


def test_reading_a_gateway_yaml_team_writes_no_row(engine: Engine, admin: TestClient) -> None:
    assert admin.get(f"{TEAMS}/search").json() == {"id": "search", "locked": True, "members": []}
    with engine.connect() as connection:
        assert connection.execute(select(team_table.c.id).where(team_table.c.id == "search")).first() is None
    assert admin.get(f"{TEAMS}/nobody").status_code == 404


def test_a_locked_team_still_takes_members(admin: TestClient) -> None:
    assert admin.post(f"{TEAMS}/search/members", json={"member": "ana"}).status_code == 200
    assert admin.get(f"{TEAMS}/search").json()["members"] == ["ana"]


def test_members_are_added_once_and_removed(admin: TestClient) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    for _ in range(2):
        assert admin.post(f"{TEAMS}/growth/members", json={"member": "ana"}).json()["members"] == ["ana"]
    assert admin.delete(f"{TEAMS}/growth/members/ana").json()["members"] == []
    gone = admin.delete(f"{TEAMS}/growth/members/ana")
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "member_not_found"
    for member in ("", "x" * (MAX_OWNER + 1)):  # an empty name, and one longer than the column holds
        assert admin.post(f"{TEAMS}/growth/members", json={"member": member}).status_code == 422


def test_a_team_with_an_enabled_key_cannot_be_deleted(admin: TestClient) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    for name in ("old", "nightly", "ci"):
        admin.post(KEYS, json={"name": name, "team": "growth"})
    admin.post(f"{KEYS}/old/disable", params={"team": "growth"})
    error = admin.delete(f"{TEAMS}/growth").json()["error"]
    assert error["code"] == "team_in_use" and error["message"].endswith(": ci, nightly")  # a disabled key is not named
    for name in ("ci", "nightly"):
        admin.post(f"{KEYS}/{name}/disable", params={"team": "growth"})
    assert admin.delete(f"{TEAMS}/growth").status_code == 204
    refused = admin.post(f"{KEYS}/ci/enable", params={"team": "growth"})
    assert refused.status_code == 404 and refused.json()["error"]["code"] == "team_not_found"


def test_a_refused_delete_names_the_first_twenty_keys_by_name(admin: TestClient, engine: Engine) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    create_virtual_key(engine, team="growth")  # a key made before keys had names blocks too, but is not named
    for number in reversed(range(21)):
        admin.post(KEYS, json={"name": f"k{number:02}", "team": "growth"})
    named = admin.delete(f"{TEAMS}/growth").json()["error"]["message"].split(": ")[1].split(", ")
    assert named == [f"k{number:02}" for number in range(20)]


def test_a_team_whose_only_enabled_key_has_no_name_is_refused_without_names(admin: TestClient, engine: Engine) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    create_virtual_key(engine, team="growth")
    error = admin.delete(f"{TEAMS}/growth").json()["error"]
    assert (error["code"], error["message"]) == ("team_in_use", teams.MSG_IN_USE)


def test_a_key_name_is_per_team_and_routes_pick_the_team(admin: TestClient) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    assert admin.post(KEYS, json={"name": "ci"}).status_code == 201
    assert admin.post(KEYS, json={"name": "ci", "team": "growth"}).status_code == 201
    admin.post(f"{KEYS}/ci/disable", params={"team": "growth"})
    assert admin.get(f"{KEYS}/ci/usage").json()["enabled"] is True
    assert admin.get(f"{KEYS}/ci/usage", params={"team": "growth"}).json()["enabled"] is False


def test_a_new_key_takes_its_team_from_the_query_and_refuses_two_different_teams(admin: TestClient) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    assert admin.post(KEYS, params={"team": "growth"}, json={"name": "ci"}).status_code == 201
    assert admin.get(f"{KEYS}/ci/usage", params={"team": "growth"}).status_code == 200
    refused = admin.post(KEYS, params={"team": "growth"}, json={"name": "ops", "team": "default"})
    assert refused.status_code == 422 and admin.get(f"{KEYS}/ops/usage").status_code == 404
    assert admin.post(KEYS + "?team=", json={"name": "x"}).json()["error"]["code"] == "team_not_found"
    assert admin.post(KEYS + "?team=", json={"name": "x", "team": "default"}).status_code == 422


def test_a_key_in_a_missing_or_deleted_team_is_refused(admin: TestClient) -> None:
    admin.post(TEAMS, json={"id": "gone"})
    admin.delete(f"{TEAMS}/gone")
    for team in ("nowhere", "gone"):
        refused = admin.post(KEYS, json={"name": "ci", "team": team})
        assert refused.status_code == 404 and refused.json()["error"]["code"] == "team_not_found"
        assert team not in refused.json()["error"]["message"]


def test_a_gateway_yaml_team_takes_keys_with_no_row_and_no_member(admin: TestClient, data_auth: Authenticator) -> None:
    created = admin.post(KEYS, json={"name": "ci", "team": "search", "owner": "someone"})
    assert created.status_code == 201
    assert data_auth.authenticate(bearer(created.json()["key"])).team == "search"


@pytest.mark.parametrize("body", [{"id": ""}, {"id": "Has Space"}, {"id": "x" * 64}, {"id": 3}, {"name": "x"}])
def test_a_bad_team_id_is_refused_without_echoing_it(admin: TestClient, body: dict[str, object]) -> None:
    refused = admin.post(TEAMS, json=body)
    assert refused.status_code == 422 and "Has Space" not in refused.text


def test_an_unknown_team_in_a_key_route_is_not_repeated(admin: TestClient) -> None:
    refused = admin.get(f"{KEYS}/ci/usage", params={"team": "pasted-secret"})
    assert refused.status_code == 404 and "pasted-secret" not in refused.text


def test_a_deleted_team_that_gateway_yaml_names_later_is_live(engine: Engine, cache: KeyCache) -> None:
    teams.create_team(engine, "growth", ())
    keys.create_key(engine, "ci", team="growth")
    keys.set_enabled(engine, "ci", False, "growth")
    teams.add_member(engine, "growth", "ana", ())
    teams.delete_team(engine, "growth", ())
    assert operations.set_enabled(engine, "ci", True, "growth", {"growth"})["enabled"] is True
    restored = teams.read_team(engine, "growth", ())
    assert restored["locked"] is False and restored["members"] == []  # seen once the file drops it, with no old member


def test_a_member_whose_name_holds_a_slash_is_removed(admin: TestClient) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    admin.post(f"{TEAMS}/growth/members", json={"member": "ops/oncall"})
    assert admin.delete(f"{TEAMS}/growth/members/ops%2Foncall").json()["members"] == []


def test_a_budget_route_changes_only_the_key_in_its_team(admin: TestClient) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    for body in ({"name": "ci"}, {"name": "ci", "team": "growth"}):
        admin.post(KEYS, json=body)
    admin.put(f"{KEYS}/ci/budgets/month", params={"team": "growth"}, json={"limit_usd": "5"})
    assert admin.get(f"{KEYS}/ci/usage", params={"team": "growth"}).json()["budgets"]
    assert not admin.get(f"{KEYS}/ci/usage").json()["budgets"]


def test_listing_teams_reads_all_their_members_in_one_query(engine: Engine) -> None:
    for team_id in ("a", "b", "gone"):
        teams.create_team(engine, team_id, ())
        teams.add_member(engine, team_id, f"{team_id}-ana", ())
    teams.delete_team(engine, "gone", ())
    statements: list[str] = []
    listen = (engine, "before_cursor_execute", lambda *args: statements.append(args[2]))
    event.listen(*listen)
    listed = teams.list_teams(engine, {"search"})
    event.remove(*listen)
    assert sum(s.startswith("SELECT") for s in statements) == 2  # the live teams, then all their members
    assert listed == [teams.read_team(engine, team_id, {"search"}) for team_id in ("a", "b", "default", "search")]


def test_text_the_database_cannot_store_is_refused_in_the_path_query_and_body(admin: TestClient) -> None:
    admin.post(TEAMS, json={"id": "growth"})
    refused = [
        admin.get(f"{TEAMS}/gr%00owth"),
        admin.get(f"{KEYS}/ci/usage?team=gr%00owth"),
        admin.post(KEYS, json={"name": "ci", "team": "gr\x00owth"}),
        admin.post(f"{TEAMS}/growth/members", json={"member": "a\x00na"}),
        admin.delete(f"{TEAMS}/growth/members/a%00na"),
        admin.post(f"{TEAMS}/growth/members", content=b'{"member": "\\ud800"}'),
    ]
    assert [answer.json()["error"]["code"] for answer in refused] == ["invalid_request"] * len(refused)
