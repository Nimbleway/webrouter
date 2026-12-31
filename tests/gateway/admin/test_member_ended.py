"""A member credential that was replaced or revoked, or has expired, is refused wherever it is checked."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial

import pytest
from sqlalchemy import Engine, update
from tests.gateway.admin.audit_rows import audit_rows
from tests.gateway.auth.conftest import Clock, bearer

from web_router_gateway.admin import members, teams
from web_router_gateway.audit.recorder import Actor, perform
from web_router_gateway.auth import AuthCode, Authenticator, AuthError, KeyCache, Plane
from web_router_gateway.auth.records import bump
from web_router_gateway.storage.models import member_key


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


@pytest.mark.parametrize(
    ("end", "code"),
    [
        (partial(members.revoke, team="growth", member="ana", locked=()), AuthCode.KEY_DISABLED),
        (_expire, AuthCode.KEY_EXPIRED),
    ],
    ids=["revoked", "expired"],
)
def test_an_ended_credential_lists_and_changes_nothing_and_leaves_no_audit_row(
    engine: Engine, kid: str, end: Callable[[Engine], object], code: AuthCode
) -> None:
    members.create_own(engine, "growth", kid, "ci")
    end(engine)
    record = partial(perform, engine, Actor("member", kid))
    for act in (
        lambda: members.list_own(engine, "growth", kid, None),
        lambda: record("key.create", members.create_own, "growth", kid, "laptop"),
        lambda: record("key.disable", members.disable_own, "growth", kid, "ci"),
        lambda: record("key.disable", members.disable_own, "growth", kid, "not/a/name"),
    ):
        with pytest.raises(AuthError) as refusal:
            act()
        assert refusal.value.code is code
    assert audit_rows(engine) == []
