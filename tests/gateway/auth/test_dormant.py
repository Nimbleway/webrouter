"""An unused virtual key is warned about at 83 days and disabled at 90; a call or a re-enabling starts it over."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, event, select, update
from sqlalchemy.exc import OperationalError

from tests.gateway.auth.conftest import Clock, bearer
from tests.gateway.auth.test_middleware import App, _call
from web_router_gateway.admin import keys
from web_router_gateway.auth import (
    AuthCode,
    Authenticator,
    AuthError,
    KeyAuthMiddleware,
    KeyCache,
    Plane,
    create_admin_key,
)
from web_router_gateway.server import dormant
from web_router_gateway.storage.models import admin_key, virtual_key

START = datetime(2027, 1, 1, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


@pytest.fixture
def token(engine: Engine) -> str:
    """A key named ``ci`` created at :data:`START` and never used."""
    new = keys.create_key(engine, "ci")
    with engine.begin() as connection:
        connection.execute(update(virtual_key).values(created_at=START))
    return new.token


@pytest.fixture
def said(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.WARNING, logger=dormant.__name__)
    return caplog


def _pass(engine: Engine, cache: KeyCache, idle: timedelta, said: pytest.LogCaptureFixture) -> list[str]:
    """Run one pass ``idle`` after :data:`START`; return which lines it logged."""
    said.clear()
    dormant.check_keys(engine, cache, START + idle)
    return ["disabled" if record.msg == dormant.MSG_DISABLED else "warned" for record in said.records]


def _days(count: int) -> timedelta:
    return timedelta(days=count)


def _enabled(engine: Engine) -> bool:
    return keys.find_key(engine, "ci").enabled


async def _use(cache: KeyCache, token: str, plane: Plane = Plane.DATA) -> int:
    sent = await _call(KeyAuthMiddleware(App(), Authenticator(plane, cache)), headers=[bearer(token)])
    return int(sent[0]["status"])


def test_a_key_is_warned_about_at_83_days_and_disabled_at_90_once_each(
    engine: Engine, cache: KeyCache, token: str, said: pytest.LogCaptureFixture
) -> None:
    assert _pass(engine, cache, _days(83) - MINUTE, said) == []
    assert _pass(engine, cache, _days(83), said) == ["warned"]
    assert token not in said.text and keys.find_key(engine, "ci").kid in said.text
    assert _pass(engine, cache, _days(83), said) == []
    assert _pass(engine, cache, _days(90) - MINUTE, said) == [] and _enabled(engine)
    assert _pass(engine, cache, _days(90), said) == ["disabled"] and not _enabled(engine)
    assert _pass(engine, cache, _days(200), said) == []


async def test_a_disabled_key_is_refused_within_a_second_though_it_was_cached(
    engine: Engine, cache: KeyCache, clock: Clock, token: str
) -> None:
    dormant.check_keys(engine, cache, START + _days(83))
    data = Authenticator(Plane.DATA, cache)
    data.authenticate(bearer(token))  # cached, but not counted: only the listener's middleware counts a use
    dormant.check_keys(engine, cache, START + _days(90))
    clock.now += 1.1
    with pytest.raises(AuthError) as refused:
        data.authenticate(bearer(token))
    assert refused.value.code is AuthCode.KEY_DISABLED


async def test_a_call_after_the_warning_starts_the_days_over(
    engine: Engine, cache: KeyCache, token: str, said: pytest.LogCaptureFixture
) -> None:
    assert _pass(engine, cache, _days(83), said) == ["warned"]
    assert await _use(cache, token) == 200
    assert _pass(engine, cache, _days(85), said) == []
    assert _pass(engine, cache, _days(85 + 83) - MINUTE, said) == [] and _enabled(engine)
    assert _pass(engine, cache, _days(85 + 83), said) == ["warned"]
    assert _pass(engine, cache, _days(85 + 90), said) == ["disabled"]


async def test_a_call_from_a_refused_address_is_no_use(engine: Engine, cache: KeyCache) -> None:
    new = keys.create_key(engine, "ci", allowed_cidrs=["192.0.2.0/24"])
    assert await _use(cache, new.token) == 403
    assert cache.take_uses() == set()


async def test_enabling_a_disabled_key_gives_it_90_more_days(
    engine: Engine, cache: KeyCache, clock: Clock, token: str, said: pytest.LogCaptureFixture
) -> None:
    for day in (83, 90):
        dormant.check_keys(engine, cache, START + _days(day))
    before = datetime.now(UTC)
    assert keys.set_enabled(engine, "ci", True).enabled
    clock.now += 1.1
    assert await _use(cache, token) == 200
    cache.take_uses()  # so only the re-enabling counts
    said.clear()
    dormant.check_keys(engine, cache, before + _days(83) - MINUTE)
    assert said.records == [] and _enabled(engine)
    after = datetime.now(UTC)
    dormant.check_keys(engine, cache, after + _days(83))
    dormant.check_keys(engine, cache, after + _days(90))
    assert [record.msg for record in said.records] == [dormant.MSG_WARNED, dormant.MSG_DISABLED]


def test_a_key_past_90_days_when_the_gateway_comes_back_still_gets_its_week(
    engine: Engine, cache: KeyCache, token: str, said: pytest.LogCaptureFixture
) -> None:
    assert _pass(engine, cache, _days(120), said) == ["warned"]
    assert _pass(engine, cache, _days(127) - MINUTE, said) == [] and _enabled(engine)
    assert _pass(engine, cache, _days(127), said) == ["disabled"]


@pytest.mark.parametrize("column", ["disabled_at", "deleted_at"])
def test_a_key_already_switched_off_is_left_alone(
    engine: Engine, cache: KeyCache, token: str, said: pytest.LogCaptureFixture, column: str
) -> None:
    with engine.begin() as connection:
        connection.execute(update(virtual_key).values({column: START}))
    assert _pass(engine, cache, _days(83), said) == []
    assert _pass(engine, cache, _days(90), said) == []


@pytest.mark.parametrize("day", [83, 90])
def test_two_workers_at_once_act_once(
    engine: Engine, cache: KeyCache, token: str, said: pytest.LogCaptureFixture, day: int
) -> None:
    """The second worker reads the key as due, then waits on the first one's row and must find it taken."""
    if day == 90:
        dormant.check_keys(engine, cache, START + _days(83))
        said.clear()
    second = threading.Thread(target=dormant.check_keys, args=(engine, KeyCache(engine), START + _days(day)))
    started: list[bool] = []

    def start_second(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if statement.startswith("UPDATE virtual_key") and not started:
            started.append(True)
            second.start()
            second.join(0.3)  # on PostgreSQL it is now waiting on the row; on SQLite, on the store's write lock

    event.listen(engine, "after_cursor_execute", start_second)
    dormant.check_keys(engine, cache, START + _days(day))
    second.join(10)
    assert started and not second.is_alive()
    assert len(said.records) == 1


async def test_a_use_the_store_missed_is_written_by_the_next_pass(
    engine: Engine, cache: KeyCache, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    dormant.check_keys(engine, cache, START + _days(83))
    assert await _use(cache, token) == 200

    class Down:
        def begin(self) -> Any:
            raise OperationalError("update", {}, Exception("store down"))

    with pytest.raises(OperationalError):
        dormant.check_keys(Down(), cache, START + _days(90))  # type: ignore[arg-type]
    dormant.check_keys(engine, cache, START + _days(90))
    assert _enabled(engine)


async def test_an_admin_key_is_never_disabled(engine: Engine, cache: KeyCache, said: pytest.LogCaptureFixture) -> None:
    admin = create_admin_key(engine, actor="ops")
    assert await _use(cache, admin.token, Plane.ADMIN) == 200
    assert cache.take_uses() == set()
    assert _pass(engine, cache, _days(10_000), said) == []
    with engine.connect() as connection:
        assert connection.execute(select(admin_key.c.revoked_at)).scalar_one() is None
