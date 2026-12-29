"""A member acting while an admin takes their access away: whichever runs second sees what the first wrote."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial

import pytest
from sqlalchemy import Connection, Engine, delete, select, update
from tests.gateway.admin.audit_rows import audit_rows
from tests.gateway.admin.test_team_races import HELD
from tests.gateway.auth.conftest import Clock, bearer

from web_router_gateway.admin import keys, members, operations, teams
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.audit.recorder import Actor, perform
from web_router_gateway.auth import AuthCode, Authenticator, AuthError, KeyCache, Plane
from web_router_gateway.auth.records import bump
from web_router_gateway.budgets.key_windows import open_member_window
from web_router_gateway.storage.models import budget_windows, member_key, team_member, virtual_key


@pytest.fixture
def kid(engine: Engine) -> str:
    """The credential of ``ana`` of team ``growth``, which allows one key."""
    teams.create_team(engine, "growth", ())
    teams.add_member(engine, "growth", "ana", ())
    _, shown = members.issue(engine, "growth", "ana", period="day", limit_usd="1", max_keys=1)
    return str(shown["kid"])


def test_two_creates_at_once_never_pass_the_key_limit(engine: Engine, kid: str) -> None:
    refused: list[AdminCode] = []

    def create(name: str) -> None:
        try:
            members.create_own(engine, "growth", kid, name)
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


def test_a_create_whose_credential_was_just_revoked_leaves_no_audit_row(engine: Engine, kid: str) -> None:
    members.revoke(engine, "growth", "ana", ())
    with pytest.raises(AuthError):
        perform(engine, Actor("member", kid), "key.create", members.create_own, "growth", kid, "ci")
    assert audit_rows(engine) == []


def _expire(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(update(member_key).values(expires_at=datetime.now(UTC)))
        bump(connection)


@pytest.mark.parametrize(
    ("end", "code"),
    [
        (lambda db: members.issue(db, "growth", "ana", period="day", limit_usd="1"), AuthCode.INVALID_KEY),
        (lambda db: members.revoke(db, "growth", "ana", ()), AuthCode.KEY_DISABLED),
        (lambda db: teams.delete_team(db, "growth", ()), AuthCode.KEY_DISABLED),
        (_expire, AuthCode.KEY_EXPIRED),
    ],
    ids=["replaced", "revoked", "team deleted", "expired"],
)
@pytest.mark.usefixtures("kid")
def test_the_key_cache_drops_an_ended_credential_within_seconds(
    engine: Engine, cache: KeyCache, clock: Clock, end: Callable[[Engine], object], code: AuthCode
) -> None:
    token, _ = members.issue(engine, "growth", "ana", period="day", limit_usd="1")
    auth = Authenticator(Plane.MEMBER, cache)
    auth.authenticate(bearer(token))
    end(engine)
    clock.now += 2  # past the version check, well within the time a cached key is kept
    with pytest.raises(AuthError) as refusal:
        auth.authenticate(bearer(token))
    assert refusal.value.code is code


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
