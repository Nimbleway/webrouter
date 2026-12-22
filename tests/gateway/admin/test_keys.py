"""Named virtual keys in the default team: unique names, disable within the cache's second, no secret shown."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine
from tests.gateway.auth.conftest import Clock, bearer

from web_router_gateway.admin import keys, operations
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.auth import AuthCode, Authenticator, AuthError, KeyCache, Plane, create_virtual_key
from web_router_gateway.storage.models import virtual_key


def _code(call: object, *args: object, **kwargs: object) -> AdminCode:
    with pytest.raises(AdminError) as refused:
        call(*args, **kwargs)  # type: ignore[operator]
    return refused.value.code


def test_a_new_key_is_found_by_name_in_the_default_team(engine: Engine) -> None:
    new = keys.create_key(engine, "ci-bot", owner="ops")
    found = keys.find_key(engine, "ci-bot")
    assert found == keys.KeyInfo(new.kid, "ci-bot", keys.DEFAULT_TEAM, "ops", enabled=True)


@pytest.mark.parametrize("name", ["", "CI", "-lead", "has space", "a" * 64, "dot.ted", "é"])
def test_a_bad_name_is_refused_and_creates_nothing(engine: Engine, name: str) -> None:
    assert _code(keys.create_key, engine, name) is AdminCode.INVALID_REQUEST


@pytest.mark.parametrize("name", ["a", "ci-bot", "ci_bot_2", "9" * 63])
def test_good_names_are_accepted(engine: Engine, name: str) -> None:
    assert keys.create_key(engine, name).plane is Plane.DATA


def test_a_name_is_unique_in_its_team(engine: Engine) -> None:
    keys.create_key(engine, "ci-bot")
    assert _code(keys.create_key, engine, "ci-bot") is AdminCode.NAME_TAKEN
    assert create_virtual_key(engine, team="other", alias="ci-bot").plane is Plane.DATA


def test_an_unknown_or_unnamed_key_is_not_found(engine: Engine) -> None:
    create_virtual_key(engine, team=keys.DEFAULT_TEAM)  # no alias: the admin cannot address it by name
    assert _code(keys.find_key, engine, "ci-bot") is AdminCode.KEY_NOT_FOUND
    assert _code(keys.set_enabled, engine, "ci-bot", False) is AdminCode.KEY_NOT_FOUND


def test_a_token_pasted_as_a_name_is_not_echoed(engine: Engine) -> None:
    token = create_virtual_key(engine, team="other").token
    with pytest.raises(AdminError) as refused:
        keys.find_key(engine, token)
    assert token not in refused.value.message and token.split("_")[2] not in refused.value.message


def test_disable_stops_the_key_within_a_second_and_enable_restores_it(
    engine: Engine, cache: KeyCache, clock: Clock
) -> None:
    token = keys.create_key(engine, "ci-bot").token
    data = Authenticator(Plane.DATA, cache)
    data.authenticate(bearer(token))
    assert keys.set_enabled(engine, "ci-bot", False).enabled is False
    clock.now += 1.1
    with pytest.raises(AuthError) as refused:
        data.authenticate(bearer(token))
    assert refused.value.code is AuthCode.KEY_DISABLED
    assert keys.set_enabled(engine, "ci-bot", True).enabled is True
    clock.now += 1.1
    assert data.authenticate(bearer(token)).team == keys.DEFAULT_TEAM


def test_the_key_info_never_holds_the_secret(engine: Engine) -> None:
    new = keys.create_key(engine, "ci-bot")
    info = keys.find_key(engine, "ci-bot")
    assert new.token.split("_")[2] not in repr(info)


def test_a_deleted_key_is_not_found_by_any_command(engine: Engine) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    with engine.begin() as connection:
        connection.execute(virtual_key.update().where(virtual_key.c.kid == kid).values(deleted_at=datetime.now(UTC)))
    assert _code(operations.usage, engine, "ci-bot") is AdminCode.KEY_NOT_FOUND
    assert _code(operations.set_enabled, engine, "ci-bot", False) is AdminCode.KEY_NOT_FOUND
    assert _code(operations.set_budget, engine, "ci-bot", "day", 5_000_000) is AdminCode.KEY_NOT_FOUND
