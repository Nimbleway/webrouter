"""The first admin key: minted once over the local channel, refused while a usable one exists."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from tests.gateway.auth.conftest import bearer, later

from web_router_gateway.admin import bootstrap as bootstrap_module
from web_router_gateway.admin.bootstrap import bootstrap
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.auth import Authenticator, AuthError, KeyCache, Plane, create_admin_key, set_off


def test_the_first_key_opens_the_admin_listener_and_not_the_data_one(engine: Engine, cache: KeyCache) -> None:
    new = bootstrap(engine, actor="ops")
    assert new.plane is Plane.ADMIN
    assert Authenticator(Plane.ADMIN, cache).authenticate(bearer(new.token)).actor == "ops"
    with pytest.raises(AuthError):
        Authenticator(Plane.DATA, cache).authenticate(bearer(new.token))


def test_a_second_bootstrap_is_refused_unless_recovering(engine: Engine) -> None:
    first = bootstrap(engine)
    with pytest.raises(AdminError, match=first.kid) as refused:
        bootstrap(engine)
    assert refused.value.code is AdminCode.ADMIN_KEY_EXISTS
    assert bootstrap(engine, recover=True).kid != first.kid


def test_an_actor_longer_than_its_column_is_refused_before_any_write(engine: Engine) -> None:
    with pytest.raises(AdminError) as refused:
        bootstrap(engine, actor="a" * 129)
    assert refused.value.code is AdminCode.INVALID_REQUEST
    assert bootstrap(engine, actor="a" * 128).kid  # the longest the column holds still works


def test_a_revoked_key_does_not_block_a_new_bootstrap(engine: Engine) -> None:
    first = bootstrap(engine)
    set_off(engine, Plane.ADMIN, first.kid, off=True)
    assert bootstrap(engine).kid != first.kid


def test_an_expired_key_does_not_block_a_new_bootstrap(engine: Engine) -> None:
    create_admin_key(engine, actor="ops", expires_at=later(60))
    with pytest.raises(AdminError):
        bootstrap(engine)  # not expired yet
    # West of UTC the wall clock reads earlier than the expiry; the instant is still after it.
    soon = (datetime.now(UTC) + timedelta(seconds=120)).astimezone(timezone(timedelta(hours=-5)))
    assert bootstrap(engine, now=soon).plane is Plane.ADMIN


def test_concurrent_bootstraps_mint_one_key(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    read = bootstrap_module.usable_admin_kids

    def slow_read(*args: Any) -> list[str]:
        found = read(*args)
        time.sleep(0.3)  # both would read "none" here if the check did not hold a lock
        return found

    monkeypatch.setattr(bootstrap_module, "usable_admin_kids", slow_read)
    outcomes: list[str] = []

    def attempt() -> None:
        try:
            bootstrap(engine)
            outcomes.append("minted")
        except AdminError as refused:
            outcomes.append(refused.code.value)
        except OperationalError:  # SQLite's write lock timed out: still not a second key
            outcomes.append("locked")

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert outcomes.count("minted") == 1
