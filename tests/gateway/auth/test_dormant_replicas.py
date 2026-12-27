"""Several Gateways on one database check for unused keys at the same time: each key is handled once, and a use wins."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import Engine, event, select, update

from tests.gateway.auth.test_dormant import START, _days, _enabled, said, token
from web_router_gateway.admin import keys
from web_router_gateway.auth import KeyCache
from web_router_gateway.server import dormant
from web_router_gateway.storage.models import virtual_key

__all__ = ["said", "token"]


def _after_first(engine: Engine, statement: str, act: Callable[[], None]) -> list[bool]:
    """Run ``act`` once, right after the first statement that starts so; the list returned fills when it ran."""
    ran: list[bool] = []

    def hook(_connection: Any, _cursor: Any, sql: str, *_: Any) -> None:
        if sql.startswith(statement) and not ran:
            ran.append(True)
            act()

    event.listen(engine, "after_cursor_execute", hook)
    return ran


@pytest.mark.parametrize("day", [83, 90])
def test_two_workers_at_once_act_once(
    engine: Engine, cache: KeyCache, token: str, said: pytest.LogCaptureFixture, day: int
) -> None:
    """The second worker reads the key as due, then waits on the first one's row and must find it taken."""
    if day == 90:
        dormant.check_keys(engine, cache, START + _days(83))
        said.clear()
    second = threading.Thread(target=dormant.check_keys, args=(engine, KeyCache(engine), START + _days(day)))

    def start() -> None:
        second.start()
        second.join(0.3)  # on PostgreSQL it is now waiting on the row; on SQLite, on the store's write lock

    started = _after_first(engine, "UPDATE virtual_key", start)
    dormant.check_keys(engine, cache, START + _days(day))
    second.join(10)
    assert started and not second.is_alive()
    assert len(said.records) == 1


@pytest.fixture
def postgres(engine: Engine) -> Engine:
    if engine.dialect.name != "postgresql":
        pytest.skip("one Gateway at a time holds a SQLite store")
    return engine


def _used(*kids: str, engine: Engine) -> KeyCache:
    cache = KeyCache(engine)
    cache.note_uses(kids)
    return cache


def test_a_use_written_while_another_gateway_is_disabling_the_key_keeps_it(
    postgres: Engine, cache: KeyCache, token: str
) -> None:
    dormant.check_keys(postgres, cache, START + _days(83))
    other = _used(keys.find_key(postgres, "ci").kid, engine=postgres)
    now = START + _days(90)
    # The second read of the pass finds the key due to be disabled; the other Gateway's use lands before the update.
    reads: list[bool] = []

    def after_read(_connection: Any, _cursor: Any, sql: str, *_: Any) -> None:
        if sql.startswith("SELECT virtual_key"):
            reads.append(True)
            if len(reads) == 2:
                dormant._write_uses(postgres, other, now)

    event.listen(postgres, "after_cursor_execute", after_read)
    dormant.check_keys(postgres, cache, now)
    assert len(reads) == 3 and _enabled(postgres)  # the third read is the other Gateway's own


def test_enabling_a_key_while_its_use_is_written_still_gives_it_90_days(
    postgres: Engine, cache: KeyCache, token: str
) -> None:
    kid = keys.find_key(postgres, "ci").kid
    enabling = threading.Thread(target=keys.set_enabled, args=(postgres, "ci", True))

    def start() -> None:
        enabling.start()
        enabling.join(0.3)  # it now waits for the pass, which has read the key and is about to write it

    ran = _after_first(postgres, "SELECT virtual_key.kid", start)
    dormant._write_uses(postgres, _used(kid, engine=postgres), START)
    enabling.join(10)
    with postgres.connect() as connection:
        last_use = connection.execute(select(virtual_key.c.last_active_at)).scalar_one()
    assert ran and last_use != START


@pytest.mark.parametrize("first_is_warned", [False, True], ids=["warn-both", "warn-last-disable-first"])
def test_uses_and_a_pass_over_the_same_keys_never_deadlock(
    postgres: Engine, cache: KeyCache, first_is_warned: bool
) -> None:
    """The pass has updated one key and turns to the other while another Gateway writes a use of both."""
    first, last = sorted(keys.create_key(postgres, name).kid for name in ("one", "two"))
    now = START + _days(90)
    with postgres.begin() as connection:
        connection.execute(update(virtual_key).values(created_at=START))
        if first_is_warned:
            warned = update(virtual_key).where(virtual_key.c.kid == first)
            connection.execute(warned.values(idle_warned_at=START + _days(83)))
    failed: list[Exception] = []

    def write() -> None:
        try:
            dormant._write_uses(postgres, _used(first, last, engine=postgres), now)
        except Exception as exc:
            failed.append(exc)

    writer = threading.Thread(target=write)

    def start() -> None:
        writer.start()
        writer.join(0.3)  # it now waits for the key the pass has updated

    ran = _after_first(postgres, "UPDATE virtual_key", start)
    dormant.check_keys(postgres, cache, now)
    writer.join(10)
    assert ran and failed == [] and not writer.is_alive()
