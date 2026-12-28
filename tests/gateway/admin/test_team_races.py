"""A key made or switched on while its team is deleted or first written: the second writer sees what the first wrote."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, update

from web_router_gateway.admin import keys, operations, teams
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.storage.models import team

HELD = 0.3  # long enough for the other writer to reach the row and wait on it


def test_a_delete_waits_for_a_key_being_made_in_the_team_and_then_refuses(engine: Engine) -> None:
    teams.create_team(engine, "growth", ())
    refusals: list[AdminError] = []

    def delete() -> None:
        try:
            teams.delete_team(engine, "growth", ())
        except AdminError as refusal:
            refusals.append(refusal)

    deleter = threading.Thread(target=delete)
    with engine.begin() as connection:
        teams.live_team(connection, "growth", ())  # as a key create does, before it writes the key
        deleter.start()
        time.sleep(HELD)
        assert deleter.is_alive(), "the delete did not wait for the team's row"
        keys.create_key(connection, "ci", team="growth")
    deleter.join(5)
    assert [refusal.code for refusal in refusals] == [AdminCode.TEAM_IN_USE]


def test_an_enable_waits_for_its_team_being_deleted_and_then_refuses(engine: Engine) -> None:
    teams.create_team(engine, "growth", ())
    keys.create_key(engine, "ci", team="growth")
    keys.set_enabled(engine, "ci", False, "growth")
    refusals: list[AdminError] = []

    def enable() -> None:
        try:
            operations.set_enabled(engine, "ci", True, "growth")
        except AdminError as refusal:
            refusals.append(refusal)

    enabler = threading.Thread(target=enable)
    with engine.begin() as connection:
        teams.live_team(connection, "growth", ())  # as a delete does, before it marks the team deleted
        enabler.start()
        time.sleep(HELD)
        assert enabler.is_alive(), "the enable did not wait for the team's row"
        connection.execute(update(team).where(team.c.id == "growth").values(deleted_at=datetime.now(UTC)))
    enabler.join(5)
    assert [refusal.code for refusal in refusals] == [AdminCode.TEAM_NOT_FOUND]
    assert keys.find_key(engine, "ci", "growth").enabled is False


def test_a_second_first_write_to_a_gateway_yaml_team_waits_and_then_makes_its_key(engine: Engine) -> None:
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer")
    made: list[str] = []

    def make() -> None:
        with engine.begin() as connection:
            teams.live_team(connection, "ml", {"ml"})
            made.append(keys.create_key(connection, "ci", team="ml").kid)

    maker = threading.Thread(target=make)
    with engine.begin() as connection:
        teams.live_team(connection, "ml", {"ml"})  # the team's first write inserts its row
        maker.start()
        time.sleep(HELD)
        assert maker.is_alive(), "the second write did not wait for the first one's row"
    maker.join(5)
    assert not maker.is_alive() and len(made) == 1 and keys.find_key(engine, "ci", "ml").kid == made[0]
