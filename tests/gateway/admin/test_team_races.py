"""A key made or switched on while its team is deleted or first written, or its service account revoked:
the second writer sees what the first wrote."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial

import pytest
from sqlalchemy import Engine, update

from web_router_gateway.admin import keys, operations, service_accounts, teams
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.storage.models import service_account, team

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


def _refused_while_revoked(engine: Engine, work: Callable[[], object]) -> list[AdminCode]:
    """Run ``work`` while the team's row is held and the account revoked; the codes it was refused with.

    On SQLite the second writer already waits at BEGIN, so only PostgreSQL proves the row lock.
    """
    refusals: list[AdminCode] = []

    def attempt() -> None:
        try:
            work()
        except AdminError as refusal:
            refusals.append(refusal.code)

    worker = threading.Thread(target=attempt)
    with engine.begin() as connection:
        teams.live_team(connection, "growth", ())  # as a revoke does, before it marks the account revoked
        worker.start()
        time.sleep(HELD)
        assert worker.is_alive(), "the write did not wait for the team's row"
        match = (service_account.c.team == "growth", service_account.c.name == "ci-bot")
        connection.execute(update(service_account).where(*match).values(revoked_at=datetime.now(UTC)))
    worker.join(5)
    return refusals


def test_a_key_made_while_its_account_is_revoked_is_refused(engine: Engine) -> None:
    teams.create_team(engine, "growth", ())
    service_accounts.create(engine, "growth", "ci-bot", ())
    make = partial(operations.create, engine, "deploy", team="growth", service_account="ci-bot")
    assert _refused_while_revoked(engine, make) == [AdminCode.SERVICE_ACCOUNT_NOT_FOUND]
    with pytest.raises(AdminError):
        keys.find_key(engine, "deploy", "growth")


def test_a_key_enabled_while_its_account_is_revoked_stays_off(engine: Engine) -> None:
    teams.create_team(engine, "growth", ())
    service_accounts.create(engine, "growth", "ci-bot", ())
    operations.create(engine, "deploy", team="growth", service_account="ci-bot")
    keys.set_enabled(engine, "deploy", False, "growth")
    enable = partial(operations.set_enabled, engine, "deploy", True, "growth")
    assert _refused_while_revoked(engine, enable) == [AdminCode.SERVICE_ACCOUNT_NOT_FOUND]
    assert keys.find_key(engine, "deploy", "growth").enabled is False


def test_a_revoke_waits_for_a_key_being_made_for_its_account_and_then_disables_it(engine: Engine) -> None:
    """On SQLite the revoke already waits at BEGIN, so only PostgreSQL proves it takes the team's row."""
    teams.create_team(engine, "growth", ())
    service_accounts.create(engine, "growth", "ci-bot", ())
    revoked: list[dict[str, object]] = []
    revoker = threading.Thread(target=lambda: revoked.append(service_accounts.revoke(engine, "growth", "ci-bot", ())))
    with engine.begin() as connection:
        teams.live_team(connection, "growth", ())  # as a key create does, before it writes the key
        revoker.start()
        time.sleep(HELD)
        assert revoker.is_alive(), "the revoke did not wait for the team's row"
        keys.create_key(connection, "deploy", team="growth", service_account="ci-bot")
    revoker.join(5)
    assert [result["keys_disabled"] for result in revoked] == [1]
    assert keys.find_key(engine, "deploy", "growth").enabled is False
