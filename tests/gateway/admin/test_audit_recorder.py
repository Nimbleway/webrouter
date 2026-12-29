"""A change and its audit row land together or not at all, and only listed arguments reach a row."""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, insert, select, text, update
from tests.gateway.admin.audit_rows import audit_rows

from web_router_gateway.admin import keys, operations, teams
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.audit import recorder
from web_router_gateway.audit.recorder import CLI, Actor, perform
from web_router_gateway.auth.keys import Plane, generate
from web_router_gateway.auth.records import create_virtual_key
from web_router_gateway.storage import GatewayStoreError
from web_router_gateway.storage.models import audit_event, team, virtual_key

ADMIN = Actor("admin", "a" * 12, "dana")
SECRET = "wrk_a-secret"


def _refuse(_connection: Connection, team_id: str) -> None:
    raise AdminError(AdminCode.TEAM_NOT_FOUND, "no")


def _attempt(engine: Engine, actor: Actor = ADMIN) -> None:
    with pytest.raises(AdminError, match="no"):
        perform(engine, actor, "team.delete", _refuse, "default")


def _drop_table(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE audit_event"))


def test_an_action_nobody_listed_is_recorded_with_none_of_its_arguments(engine: Engine) -> None:
    def rotate(_connection: Connection, team: str, name: str, *, secret: str) -> str:
        return SECRET

    assert perform(engine, ADMIN, "webhook.rotate", rotate, SECRET, SECRET, secret=SECRET) == SECRET
    (row,) = audit_rows(engine)
    assert (row["action"], row["team"], row["target"], row["delta"]) == ("webhook.rotate", None, None, {})
    assert SECRET not in str(row)


def test_a_default_the_caller_left_out_is_recorded(engine: Engine) -> None:
    perform(engine, ADMIN, "key.create", operations.create, "ci")
    (row,) = audit_rows(engine)
    assert (row["team"], row["delta"]) == (
        "default",
        {"owner": None, "service_account": None, "allowed_cidrs": [], "limits": []},
    )


def test_a_name_that_passed_to_another_key_still_tells_the_two_apart(engine: Engine) -> None:
    teams.create_team(engine, "growth", ())
    first = keys.create_key(engine, "ci")
    perform(engine, ADMIN, "key.disable", operations.set_enabled, "ci", False)
    with engine.begin() as connection:
        connection.execute(update(virtual_key).values(team="growth"))
    second = keys.create_key(engine, "ci")
    perform(engine, ADMIN, "key.disable", operations.set_enabled, "ci", False)
    with pytest.raises(AdminError):
        perform(engine, ADMIN, "key.budget", operations.set_budget, "ci", "day", "-1")
    assert [row["target_key_id"] for row in audit_rows(engine)] == [first.kid, second.kid, second.kid]


def test_a_gateway_key_pasted_as_a_name_is_masked(engine: Engine) -> None:
    pasted = generate(Plane.DATA)
    perform(engine, ADMIN, "member.add", teams.add_member, "default", pasted.token, ())
    perform(engine, Actor("admin", "a" * 12, pasted.token), "key.create", operations.create, "ci", owner=pasted.token)
    perform(engine, ADMIN, "team.create", teams.create_team, pasted.token[:60], ())
    rows = audit_rows(engine)
    shown = f"wrk_{pasted.kid}_***"
    assert rows[2]["team"] == shown
    assert (rows[0]["target"], rows[1]["delta"]["owner"], rows[1]["actor_name"]) == (shown, shown, shown)


@pytest.mark.parametrize("name", ["\ud800", "a\x00b"])
def test_a_refused_name_no_database_can_hold_is_still_a_refusal(engine: Engine, name: str) -> None:
    with pytest.raises(AdminError):
        perform(engine, ADMIN, "team.create", teams.create_team, name, ())
    with pytest.raises(AdminError):
        perform(engine, ADMIN, "key.create", operations.create, name)
    assert [(row["action"], row["target"]) for row in audit_rows(engine)] == [
        ("team.create", None),
        ("key.create", None),
    ]


@pytest.mark.parametrize("unnamed", [1, 2])
def test_a_refusal_whose_name_is_left_out_is_not_pinned_on_an_unnamed_key(engine: Engine, unnamed: int) -> None:
    for _ in range(unnamed):
        create_virtual_key(engine, team="default")
    with pytest.raises(AdminError):
        perform(engine, ADMIN, "key.disable", operations.set_enabled, "a\nb", False)
    (row,) = audit_rows(engine)
    assert (row["team"], row["target"], row["target_key_id"]) == ("default", None, None)


def test_a_change_whose_row_cannot_be_written_is_rolled_back(engine: Engine) -> None:
    _drop_table(engine)
    with pytest.raises(GatewayStoreError, match="saving the change and its audit row") as failed:
        perform(engine, ADMIN, "team.create", teams.create_team, "growth", ())
    assert failed.value.__cause__ is None and failed.value.__suppress_context__
    assert "growth" not in str(failed.value)
    with engine.connect() as connection:
        assert connection.execute(select(team.c.id).where(team.c.id == "growth")).first() is None


def test_a_refusal_reaches_the_caller_when_its_row_cannot_be_written(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    _drop_table(engine)
    _attempt(engine)
    assert "a refused team.delete (team_not_found) is missing from the audit log" in caplog.text


def test_a_refused_change_leaves_only_its_row(engine: Engine) -> None:
    def half(connection: Connection, team_id: str, member: str) -> None:
        connection.execute(insert(team).values(id=team_id, created_at=datetime.now(UTC)))
        _refuse(connection, team_id)

    with pytest.raises(AdminError):
        perform(engine, ADMIN, "member.add", half, "growth", SECRET)
    with engine.connect() as connection:
        assert connection.execute(select(team.c.id).where(team.c.id == "growth")).first() is None
    assert [(row["team"], row["target"], row["outcome"]) for row in audit_rows(engine)] == [
        (None, None, "team_not_found")
    ]


def test_refusals_past_the_cap_are_skipped_for_that_key_alone_and_changes_never(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    actor = Actor("admin", generate(Plane.ADMIN).kid, "dana")  # its own, as each actor is warned about once an hour
    caplog.set_level(logging.WARNING)
    for _ in range(3):
        perform(engine, actor, "member.add", teams.add_member, "default", "ana", ())  # not counted
        _attempt(engine, actor)
    assert not caplog.records
    monkeypatch.setattr(recorder, "REFUSALS_PER_HOUR", 2)  # already passed, as by refusals that ran at the same time
    for _ in range(3):
        _attempt(engine, actor)
    assert len(caplog.records) == 1 and "skips more" in caplog.text
    _attempt(engine, CLI)
    _attempt(engine, Actor("admin", "b" * 12, "dana"))
    perform(engine, actor, "team.create", teams.create_team, "growth", ())
    outcomes = [(row["actor_key_id"], row["outcome"]) for row in audit_rows(engine)]
    assert outcomes[-3:] == [(None, "team_not_found"), ("b" * 12, "team_not_found"), (actor.key_id, "done")]
    assert outcomes[:-3].count((actor.key_id, "team_not_found")) == 3


def test_the_cap_counts_the_last_hour_only(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recorder, "REFUSALS_PER_HOUR", 1)
    _attempt(engine)
    with engine.begin() as connection:
        connection.execute(update(audit_event).values(at=datetime.now(UTC) - timedelta(minutes=59)))
    _attempt(engine)
    assert len(audit_rows(engine)) == 1
    with engine.begin() as connection:
        connection.execute(update(audit_event).values(at=datetime.now(UTC) - timedelta(minutes=61)))
    _attempt(engine)
    assert len(audit_rows(engine)) == 2


def test_a_failure_that_is_no_refusal_is_not_recorded(engine: Engine) -> None:
    def crash(_connection: Connection) -> Any:
        raise RuntimeError("bug")

    with pytest.raises(RuntimeError):
        perform(engine, ADMIN, "team.create", crash)
    assert audit_rows(engine) == []


def test_a_recorded_enable_waits_for_its_team_being_deleted_and_then_refuses(engine: Engine) -> None:
    teams.create_team(engine, "growth", ())
    keys.create_key(engine, "ci", team="growth")
    keys.set_enabled(engine, "ci", False, "growth")

    def enable() -> None:
        with pytest.raises(AdminError):
            perform(engine, ADMIN, "key.enable", operations.set_enabled, "ci", True, "growth")

    enabler = threading.Thread(target=enable)
    with engine.begin() as connection:
        enabler.start()
        teams.delete_team(connection, "growth", ())
        time.sleep(0.3)  # long enough for the enable to reach the team's row
        assert enabler.is_alive(), "the enable did not wait for the team's row"
    enabler.join(5)
    assert keys.find_key(engine, "ci", "growth").enabled is False
    (row,) = audit_rows(engine)
    assert (row["target"], row["outcome"]) == ("ci", "team_not_found")
