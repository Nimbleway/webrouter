"""A member acting while an admin takes their access away: whichever runs second sees what the first wrote."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial

import pytest
from sqlalchemy import Connection, Engine, delete, select, update
from tests.gateway.admin.test_team_races import HELD

from web_router_gateway.admin import keys, members, operations, teams
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.auth import AuthCode, AuthError
from web_router_gateway.auth.records import bump
from web_router_gateway.budgets.key_windows import open_member_window
from web_router_gateway.storage.models import budget_windows, member_key, team_member, virtual_key


def _meanwhile(engine: Engine, act: Callable[[], object], write: Callable[[Connection], object]) -> Exception:
    """The refusal of ``act``, started while a transaction holds the team's row and then does ``write``."""
    raised: list[Exception] = []

    def run() -> None:
        try:
            act()
        except (AdminError, AuthError) as refusal:
            raised.append(refusal)

    _waits(engine, run, write)
    assert len(raised) == 1, "it was not refused"
    return raised[0]


def _waits(engine: Engine, act: Callable[[], object], write: Callable[[Connection], object]) -> None:
    """Start ``act`` while a transaction holds the team's row, do ``write`` in it, then let ``act`` finish."""
    waiting = threading.Thread(target=act)
    with engine.begin() as connection:
        teams.live_team(connection, "growth", ())
        waiting.start()
        time.sleep(HELD)
        assert waiting.is_alive(), "it did not wait for the team's row"
        write(connection)
    waiting.join(10)


@pytest.mark.parametrize("message", [members.MSG_KEY_LIMIT, members.MSG_DAY_LIMIT], ids=["enabled", "in a day"])
def test_a_create_waits_for_another_and_then_counts_its_key(
    engine: Engine, kid: str, message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if message == members.MSG_DAY_LIMIT:  # both limits are reached then, and deleting a key would not help
        monkeypatch.setattr(members, "MAX_NEW_KEYS", 1)
    refusal = _meanwhile(
        engine,
        lambda: members.create_own(engine, "growth", kid, "second"),
        lambda connection: members.create_own(connection, "growth", kid, "first"),
    )
    assert isinstance(refusal, AdminError) and refusal.message == message


@pytest.mark.parametrize(("end", "stays_on"), [(teams.remove_member, False), (members.revoke, True)])
def test_a_removal_or_revocation_waits_for_a_key_being_made(
    engine: Engine, kid: str, end: Callable[..., object], stays_on: bool
) -> None:
    """On SQLite both already wait at BEGIN, so only PostgreSQL proves they take the team's row."""
    make = partial(members.create_own, team="growth", kid=kid, name="ci")
    _waits(engine, lambda: end(engine, "growth", "ana", ()), make)
    assert keys.find_key(engine, "ci", "growth").enabled is stays_on
    with pytest.raises(AuthError):
        members.disable_own(engine, "growth", kid, "ci")


def test_a_create_waits_for_a_revocation_and_then_refuses(engine: Engine, kid: str) -> None:
    refusal = _meanwhile(
        engine,
        lambda: members.create_own(engine, "growth", kid, "ci"),
        lambda connection: teams.revoke_credentials(connection, member_key.c.team == "growth"),
    )
    assert isinstance(refusal, AuthError) and refusal.code is AuthCode.KEY_DISABLED


def test_a_disable_waits_for_a_revocation_and_then_refuses(engine: Engine, kid: str) -> None:
    members.create_own(engine, "growth", kid, "ci")
    refused: list[AuthCode] = []

    def disable() -> None:
        try:
            members.disable_own(engine, "growth", kid, "ci")
        except AuthError as refusal:
            refused.append(refusal.code)

    disabling = threading.Thread(target=disable)
    with engine.begin() as connection:
        members.revoke(connection, "growth", "ana", ())
        disabling.start()
        time.sleep(HELD)
        assert disabling.is_alive(), "it did not wait for the credential's row"
    disabling.join(10)
    assert refused == [AuthCode.KEY_DISABLED]
    assert keys.find_key(engine, "ci", "growth").enabled


def test_an_enable_waits_for_its_makers_removal_and_then_refuses(engine: Engine, kid: str) -> None:
    members.create_own(engine, "growth", kid, "ci")
    keys.set_enabled(engine, "ci", False, "growth")
    refusal = _meanwhile(
        engine,
        lambda: operations.set_enabled(engine, "ci", True, "growth"),
        lambda connection: connection.execute(delete(team_member)),
    )
    assert isinstance(refusal, AdminError) and refusal.code is AdminCode.MEMBER_NOT_FOUND
    assert not keys.find_key(engine, "ci", "growth").enabled


def test_an_issue_waits_for_the_members_removal_and_then_refuses(engine: Engine, kid: str) -> None:
    refusal = _meanwhile(
        engine,
        lambda: members.issue(engine, "growth", "ana", period="day", limit_usd="1"),
        lambda connection: connection.execute(delete(team_member)),
    )
    assert isinstance(refusal, AdminError) and refusal.code is AdminCode.MEMBER_NOT_FOUND


def test_a_removal_waits_for_a_key_being_disabled_and_then_succeeds(engine: Engine, kid: str) -> None:
    """Both write the key and then raise the version; in any other order PostgreSQL finds a deadlock."""
    members.create_own(engine, "growth", kid, "ci")
    left: list[object] = []
    removing = threading.Thread(target=lambda: left.append(teams.remove_member(engine, "growth", "ana", ())))
    with engine.begin() as connection:
        connection.execute(update(virtual_key).values(disabled_at=datetime.now(UTC)))
        removing.start()
        time.sleep(HELD)
        bump(connection)
    removing.join(10)
    assert left == [{"id": "growth", "locked": False, "members": []}]


@pytest.mark.usefixtures("kid")
def test_a_first_call_waits_for_a_new_limit_and_then_uses_it(engine: Engine) -> None:
    def call() -> None:
        with engine.connect() as connection:
            open_member_window(connection, "growth", "ana", timezone="UTC", now=datetime.now(UTC))

    calling = threading.Thread(target=call)
    with engine.begin() as connection:
        members.issue(connection, "growth", "ana", period="lifetime", limit_usd="5")
        calling.start()
        time.sleep(HELD)
    calling.join(10)
    with engine.connect() as connection:
        assert connection.execute(select(budget_windows.c.limit_micros)).scalars().all() == [5_000_000]
