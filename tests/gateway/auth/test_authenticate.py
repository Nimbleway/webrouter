"""Corrupt, unknown, wrong-secret, disabled, expired and wrong-plane keys are refused; good keys name their caller."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import Engine, update

from tests.gateway.auth.conftest import Clock, bearer, forge, later
from web_router_gateway.auth import (
    AuthCode,
    Authenticator,
    AuthError,
    KeyCache,
    Plane,
    create_admin_key,
    create_virtual_key,
    generate,
    rotate,
    set_off,
)
from web_router_gateway.storage.models import admin_key, virtual_key


def _refusal(auth: Authenticator, header: str | None) -> AuthCode:
    with pytest.raises(AuthError) as caught:
        auth.authenticate(header)
    return caught.value.code


def test_a_virtual_key_names_its_team_and_owner(engine: Engine, data_auth: Authenticator) -> None:
    new = create_virtual_key(engine, team="research", owner="svc-crawler")
    principal = data_auth.authenticate(bearer(new.token))
    assert (principal.plane, principal.kid, principal.team, principal.owner) == (
        Plane.DATA,
        new.kid,
        "research",
        "svc-crawler",
    )
    assert principal.actor is None and principal.scopes == frozenset()


def test_an_admin_key_names_its_actor_and_scopes(engine: Engine, admin_auth: Authenticator) -> None:
    new = create_admin_key(engine, actor="ops", scopes=("keys:write", "keys:read"))
    principal = admin_auth.authenticate(f"bearer   {new.token} ")
    assert (principal.plane, principal.actor, principal.scopes) == (Plane.ADMIN, "ops", {"keys:write", "keys:read"})


@pytest.mark.parametrize("header", [None, "", "Bearer", "Basic abc", "Token x", "Bearer not-a-key"])
def test_a_missing_or_malformed_header_is_an_invalid_key(data_auth: Authenticator, header: str | None) -> None:
    assert _refusal(data_auth, header) is AuthCode.INVALID_KEY


@pytest.mark.parametrize("scheme", ["Basic", "Token", ""])
def test_a_good_key_under_another_scheme_is_refused(engine: Engine, data_auth: Authenticator, scheme: str) -> None:
    token = create_virtual_key(engine, team="t").token
    assert _refusal(data_auth, f"{scheme} {token}".strip()) is AuthCode.INVALID_KEY


class _NoSql(KeyCache):
    def __init__(self) -> None:  # never connects
        pass

    def get(self, plane: Plane, kid: str) -> None:
        raise AssertionError("the key store was read")


@pytest.mark.parametrize("plane", list(Plane))
def test_a_corrupt_or_wrong_plane_key_is_refused_without_reading_sql(plane: Plane) -> None:
    auth = Authenticator(plane, _NoSql())
    token = generate(plane).token
    broken = token[:-1] + ("a" if token[-1] != "a" else "b")
    assert _refusal(auth, bearer(broken)) is AuthCode.INVALID_KEY
    for other in set(Plane) - {plane}:
        assert _refusal(auth, bearer(generate(other).token)) is AuthCode.INVALID_KEY


def test_an_unknown_kid_is_an_invalid_key(data_auth: Authenticator) -> None:
    assert _refusal(data_auth, bearer(generate(Plane.DATA).token)) is AuthCode.INVALID_KEY


def test_the_right_kid_with_another_secret_is_refused(engine: Engine, data_auth: Authenticator) -> None:
    new = create_virtual_key(engine, team="t")
    other_secret = generate(Plane.DATA).token.split("_")[2]
    assert _refusal(data_auth, bearer(forge(Plane.DATA, new.kid, other_secret))) is AuthCode.INVALID_KEY


def test_a_disabled_key_is_refused_and_can_come_back(engine: Engine, data_auth: Authenticator, clock: Clock) -> None:
    new = create_virtual_key(engine, team="t")
    assert set_off(engine, Plane.DATA, new.kid, off=True)
    assert _refusal(data_auth, bearer(new.token)) is AuthCode.KEY_DISABLED
    set_off(engine, Plane.DATA, new.kid, off=False)
    clock.now += 1  # the next version check sees the change
    assert data_auth.authenticate(bearer(new.token)).kid == new.kid


def test_a_revoked_admin_key_is_refused(engine: Engine, admin_auth: Authenticator) -> None:
    new = create_admin_key(engine, actor="ops")
    set_off(engine, Plane.ADMIN, new.kid, off=True)
    assert _refusal(admin_auth, bearer(new.token)) is AuthCode.KEY_DISABLED


def test_revoking_an_admin_key_or_member_credential_is_final(
    engine: Engine, admin_auth: Authenticator, clock: Clock
) -> None:
    new = create_admin_key(engine, actor="ops")
    set_off(engine, Plane.ADMIN, new.kid, off=True)
    with pytest.raises(ValueError, match="cannot be switched back on"):
        set_off(engine, Plane.ADMIN, new.kid, off=False)
    with pytest.raises(ValueError, match="cannot be switched back on"):
        set_off(engine, Plane.MEMBER, "a" * 12, off=False)
    clock.now += 1  # a later version check still finds it revoked
    assert _refusal(admin_auth, bearer(new.token)) is AuthCode.KEY_DISABLED


def test_disabled_is_only_told_to_the_key_holder(engine: Engine, data_auth: Authenticator) -> None:
    new = create_virtual_key(engine, team="t")
    set_off(engine, Plane.DATA, new.kid, off=True)
    other_secret = generate(Plane.DATA).token.split("_")[2]
    assert _refusal(data_auth, bearer(forge(Plane.DATA, new.kid, other_secret))) is AuthCode.INVALID_KEY


def test_an_expired_key_is_refused(engine: Engine, data_auth: Authenticator) -> None:
    past = create_virtual_key(engine, team="t", expires_at=later(-1))
    future = create_virtual_key(engine, team="t", expires_at=later(3600))
    assert _refusal(data_auth, bearer(past.token)) is AuthCode.KEY_EXPIRED
    assert data_auth.authenticate(bearer(future.token)).kid == future.kid


def test_a_deleted_key_is_an_invalid_key(engine: Engine, data_auth: Authenticator) -> None:
    new = create_virtual_key(engine, team="t")
    with engine.begin() as connection:
        connection.execute(update(virtual_key).where(virtual_key.c.kid == new.kid).values(deleted_at=later(-1)))
    assert _refusal(data_auth, bearer(new.token)) is AuthCode.INVALID_KEY


def test_a_key_opens_only_its_own_listener(engine: Engine, data_auth: Authenticator, admin_auth: Authenticator) -> None:
    data, admin = create_virtual_key(engine, team="t"), create_admin_key(engine, actor="ops")
    assert _refusal(admin_auth, bearer(data.token)) is AuthCode.INVALID_KEY
    assert _refusal(data_auth, bearer(admin.token)) is AuthCode.INVALID_KEY


def test_a_kid_in_the_other_planes_table_does_not_open_this_one(engine: Engine, data_auth: Authenticator) -> None:
    """Relabelling an admin key as wrk_ (with a fresh checksum) still finds no virtual key."""
    admin = create_admin_key(engine, actor="ops")
    _, kid, secret, _ = admin.token.split("_")
    assert _refusal(data_auth, bearer(forge(Plane.DATA, kid, secret))) is AuthCode.INVALID_KEY


def test_rotation_accepts_the_old_secret_only_during_grace(engine: Engine, data_auth: Authenticator) -> None:
    old = create_virtual_key(engine, team="t")
    new = rotate(engine, Plane.DATA, old.kid, timedelta(hours=1))
    assert new is not None and new.kid == old.kid
    assert data_auth.authenticate(bearer(new.token)).kid == old.kid
    assert data_auth.authenticate(bearer(old.token)).kid == old.kid
    with engine.begin() as connection:
        connection.execute(update(virtual_key).where(virtual_key.c.kid == old.kid).values(grace_until=later(-1)))
    fresh = Authenticator(Plane.DATA, KeyCache(engine))
    assert _refusal(fresh, bearer(old.token)) is AuthCode.INVALID_KEY
    assert fresh.authenticate(bearer(new.token)).kid == old.kid


def test_rotating_or_disabling_a_missing_key_reports_it(engine: Engine) -> None:
    assert rotate(engine, Plane.DATA, "a" * 12, timedelta(hours=1)) is None
    assert not set_off(engine, Plane.ADMIN, "a" * 12, off=True)


def test_only_hashes_are_stored(engine: Engine) -> None:
    data, admin = create_virtual_key(engine, team="t"), create_admin_key(engine, actor="ops")
    with engine.connect() as connection:
        rows = [*connection.execute(virtual_key.select()), *connection.execute(admin_key.select())]
    stored = " ".join(str(value) for row in rows for value in row)
    for token in (data.token, admin.token):
        assert token.split("_")[2] not in stored
