"""A member acting while an admin takes their access away: whichever runs second sees what the first wrote."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from sqlalchemy import Connection, Engine, delete, select, update
from tests.gateway.admin.test_team_races import HELD

from web_router_gateway.admin import keys, members, operations, teams
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.auth import AuthCode, AuthError, Plane, Principal
from web_router_gateway.auth.records import bump
from web_router_gateway.storage.models import member_key, team_member, virtual_key


@pytest.fixture
def holder(engine: Engine) -> Principal:
    """``ana`` of team ``growth``, whose credential allows one key."""
    teams.create_team(engine, "growth", ())
    teams.add_member(engine, "growth", "ana", ())
    _, shown = members.issue(engine, "growth", "ana", period="day", limit_usd="1", max_keys=1)
    return Principal(Plane.MEMBER, shown["kid"], "growth", None, None, frozenset())


def test_two_creates_at_once_never_pass_the_key_limit(engine: Engine, holder: Principal) -> None:
    refused: list[AdminCode] = []

    def create(name: str) -> None:
        try:
            members.create_own(engine, "growth", holder.kid, name, ())
        except AdminError as refusal:
            refused.append(refusal.code)

    threads = [threading.Thread(target=create, args=(f"key-{n}",)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert refused == [AdminCode.KEY_LIMIT_REACHED] * 3
    with engine.connect() as connection:
        assert len(connection.execute(select(virtual_key.c.kid)).all()) == 1


def _meanwhile(engine: Engine, act: Callable[[], object], write: Callable[[Connection], object]) -> Exception:
    """The refusal of ``act``, started while a transaction holds the team's row and then does ``write``."""
    raised: list[Exception] = []

    def run() -> None:
        try:
            act()
        except (AdminError, AuthError) as refusal:
            raised.append(refusal)

    waiting = threading.Thread(target=run)
    with engine.begin() as connection:
        teams.live_team(connection, "growth", ())
        waiting.start()
        time.sleep(HELD)
        assert waiting.is_alive(), "it did not wait for the team's row"
        write(connection)
    waiting.join(10)
    assert len(raised) == 1, "it was not refused"
    return raised[0]


def test_a_create_waits_for_a_revocation_and_then_refuses(engine: Engine, holder: Principal) -> None:
    refusal = _meanwhile(
        engine,
        lambda: members.create_own(engine, "growth", holder.kid, "ci", ()),
        lambda connection: teams.revoke_credentials(connection, member_key.c.team == "growth"),
    )
    assert isinstance(refusal, AuthError) and refusal.code is AuthCode.KEY_DISABLED


def test_an_enable_waits_for_its_makers_removal_and_then_refuses(engine: Engine, holder: Principal) -> None:
    members.create_own(engine, "growth", holder.kid, "ci", ())
    keys.set_enabled(engine, "ci", False, "growth")
    refusal = _meanwhile(
        engine,
        lambda: operations.set_enabled(engine, "ci", True, "growth"),
        lambda connection: connection.execute(delete(team_member)),
    )
    assert isinstance(refusal, AdminError) and refusal.code is AdminCode.INVALID_REQUEST
    assert not keys.find_key(engine, "ci", "growth").enabled


def test_an_issue_waits_for_the_members_removal_and_then_refuses(engine: Engine, holder: Principal) -> None:
    refusal = _meanwhile(
        engine,
        lambda: members.issue(engine, "growth", "ana", period="day", limit_usd="1"),
        lambda connection: connection.execute(delete(team_member)),
    )
    assert isinstance(refusal, AdminError) and refusal.code is AdminCode.INVALID_REQUEST


def test_a_removal_waits_for_a_key_being_disabled_and_then_succeeds(engine: Engine, holder: Principal) -> None:
    """Both write the key and then raise the version; in any other order PostgreSQL finds a deadlock."""
    members.create_own(engine, "growth", holder.kid, "ci", ())
    left: list[object] = []
    removing = threading.Thread(target=lambda: left.append(teams.remove_member(engine, "growth", "ana", ())))
    with engine.begin() as connection:
        connection.execute(update(virtual_key).values(disabled_at=datetime.now(UTC)))
        removing.start()
        time.sleep(HELD)
        bump(connection)
    removing.join(10)
    assert left == [{"id": "growth", "locked": False, "members": []}]
