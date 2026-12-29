"""Reading the audit log over REST and from the host, with the same filters."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, insert
from starlette.testclient import TestClient
from tests.gateway.admin.conftest import Cli
from tests.gateway.auth.conftest import bearer

from web_router_gateway.admin.app import AUDIT, KEYS, build_admin_app
from web_router_gateway.admin.errors import AdminError
from web_router_gateway.admin.team_routes import TEAMS
from web_router_gateway.audit.log import DEFAULT_LIMIT, MAX_LIMIT, read_log
from web_router_gateway.auth import KeyCache, create_admin_key
from web_router_gateway.storage.models import audit_event

NOON = datetime(2026, 3, 1, 12, tzinfo=UTC)
ROW = {"actor_kind": "admin", "actor_name": "dana", "action": "key.create", "team": "a", "outcome": "done"}


def _add(engine: Engine, *rows: dict[str, object]) -> None:
    with engine.begin() as connection:
        connection.execute(insert(audit_event), [{**ROW, **row} for row in rows])


def _hours(engine: Engine, **filters: str) -> list[int]:
    return [datetime.fromisoformat(row["at"]).hour for row in read_log(engine, filters)]


def test_filters_narrow_the_log_and_combine(engine: Engine) -> None:
    _add(
        engine,
        {"at": NOON + timedelta(hours=1), "action": "key.budget"},  # written before an earlier change's row
        {"at": NOON},
        {"at": NOON + timedelta(hours=2), "actor_name": "ana"},
        {"at": NOON + timedelta(hours=3), "team": "b"},
    )
    assert _hours(engine) == [15, 14, 13, 12]
    assert _hours(engine, limit="2") == [15, 14]
    assert _hours(engine, action="key.budget") == [13]
    assert _hours(engine, team="a", actor="dana") == [13, 12]
    assert _hours(engine, since="2026-03-01T14:00:00") == [15, 14]
    assert _hours(engine, since="2026-03-01T15:00:00+02:00", until="2026-03-01T14:00:00Z") == [13]


def test_rows_of_the_same_moment_come_newest_first(engine: Engine) -> None:
    _add(engine, *({"at": NOON, "id": n, "target": str(n)} for n in (2, 5, 1, 4, 3)))
    assert [row["target"] for row in read_log(engine, {"limit": "3"})] == ["5", "4", "3"]


def test_until_reaches_the_rows_past_the_limit(engine: Engine) -> None:
    _add(engine, *({"at": NOON + timedelta(microseconds=n), "target": str(n)} for n in range(MAX_LIMIT + 5)))
    assert len(read_log(engine, {})) == DEFAULT_LIMIT
    newest = read_log(engine, {"limit": str(MAX_LIMIT)})
    older = read_log(engine, {"limit": str(MAX_LIMIT), "until": newest[-1]["at"]})
    assert [int(row["target"]) for row in newest + older] == list(reversed(range(MAX_LIMIT + 5)))


@pytest.mark.parametrize(
    "filters",
    [
        {"limit": "1001"},
        {"limit": "many"},
        {"since": "yesterday"},
        {"until": "0001-01-01T00:00:00+05:00"},
        {"team": "a\0"},
    ],
)
def test_a_filter_that_cannot_be_used_is_refused(engine: Engine, filters: dict[str, str]) -> None:
    with pytest.raises(AdminError):
        read_log(engine, filters)


def test_the_admin_api_reads_a_change_back(engine: Engine, cache: KeyCache) -> None:
    key = create_admin_key(engine, actor="dana")
    app = build_admin_app(engine, cache)
    with TestClient(app, headers={"Authorization": bearer(key.token)}) as client:
        client.post(TEAMS, json={"id": "growth"})
        made = client.post(KEYS, json={"name": "ci", "team": "growth", "owner": "ana"}).json()
        [row] = client.get(AUDIT, params={"team": "growth", "limit": "1"}).json()["items"]
        assert row.pop("at").endswith("Z")
        assert row == {
            "actor": {"kind": "admin", "key_id": key.kid, "name": "dana"},
            "action": "key.create",
            "team": "growth",
            "target": "ci",
            "target_key_id": made["kid"],
            "delta": {"owner": "ana", "service_account": None, "allowed_cidrs": [], "limits": []},
            "outcome": "done",
        }
        client.delete(f"{TEAMS}/growth")
        assert client.get(AUDIT).json()["items"][0]["outcome"] == "team_in_use"
        assert client.get(f"{AUDIT}?teem=growth").status_code == 422
        assert client.get(f"{AUDIT}?team=growth&team=search").status_code == 422
        assert client.get(AUDIT, headers={"Authorization": bearer(made["key"])}).status_code == 401


def test_member_credential_changes_are_read_back_but_not_with_the_credential(engine: Engine, cache: KeyCache) -> None:
    key = create_admin_key(engine, actor="dana")
    with TestClient(build_admin_app(engine, cache), headers={"Authorization": bearer(key.token)}) as client:
        client.post(TEAMS, json={"id": "growth"})
        client.post(f"{TEAMS}/growth/members", json={"member": "ana"})
        path = f"{TEAMS}/growth/member-credentials/ana"
        made = client.post(path, json={"budget": {"period": "day", "limit_usd": "2"}}).json()
        assert client.get(AUDIT, headers={"Authorization": bearer(made["key"])}).status_code == 401
        assert client.delete(path).status_code == 204
        revoked, issued = client.get(AUDIT, params={"team": "growth", "limit": "2"}).json()["items"]
    assert (revoked["action"], revoked["target"]) == ("member_credential.revoke", "ana")
    assert (issued["action"], issued["target"]) == ("member_credential.issue", "ana")
    assert issued["delta"] == {"period": "day", "limit_micros": 2_000_000, "max_keys": 5, "days": 90}
    assert made["key"].split("_")[2] not in str(issued)


@pytest.mark.parametrize(("team", "actor"), [("growth", "ana\u00a0lee"), ("a" * 40, "b" * 40)])
def test_filter_by_a_name_the_way_the_log_records_it(engine: Engine, cache: KeyCache, team: str, actor: str) -> None:
    key = create_admin_key(engine, actor=actor)
    with TestClient(build_admin_app(engine, cache), headers={"Authorization": bearer(key.token)}) as client:
        assert client.post(TEAMS, json={"id": team}).status_code == 201
        [row] = client.get(AUDIT, params={"team": team, "actor": actor}).json()["items"]
        shown = {"team": row["team"], "actor": row["actor"]["name"]}
        assert client.get(AUDIT, params=shown).json()["items"] == [row]


def test_the_command_takes_the_same_filters(cli: Cli) -> None:
    cli("admin", "teams", "create", "growth")
    cli("admin", "teams", "create", "search")
    code, out, _ = cli("admin", "audit", "--team", "growth", "--actor", "operator", "--since", "2026-01-01")
    assert (code, [row["team"] for row in json.loads(out)]) == (0, ["growth"])
    assert json.loads(cli("admin", "audit", "--actor", "dana")[1]) == []
    assert json.loads(cli("admin", "audit", "--since", "2999-01-01")[1]) == []
    assert cli("admin", "audit", "--limit", "0")[0] == 1
