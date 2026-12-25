"""A pass writes a used key at most once an hour, and changes a limited number of keys in one transaction."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, event, func, select, update

from tests.gateway.auth.test_dormant import START, _days
from web_router_gateway.admin import keys
from web_router_gateway.auth import KeyCache
from web_router_gateway.auth.records import utc
from web_router_gateway.server import dormant
from web_router_gateway.storage.models import virtual_key

HOUR = timedelta(hours=1)


@pytest.fixture
def three(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The ids of three keys created at :data:`START`, one more than a transaction may change."""
    monkeypatch.setattr(dormant, "BATCH", 2)
    kids = [keys.create_key(engine, name).kid for name in ("one", "two", "three")]
    with engine.begin() as connection:
        connection.execute(update(virtual_key).values(created_at=START))
    return kids


def _last_use(engine: Engine, cache: KeyCache, kid: str, now: datetime) -> datetime | None:
    """Use the key, run a pass at ``now`` and return the stored last use."""
    cache.note_uses([kid])
    dormant.check_keys(engine, cache, now)
    with engine.connect() as connection:
        return utc(
            connection.execute(select(virtual_key.c.last_active_at).where(virtual_key.c.kid == kid)).scalar_one()
        )


def _count(engine: Engine, column: str) -> int:
    with engine.connect() as connection:
        return int(connection.execute(select(func.count(virtual_key.c[column]))).scalar_one())


def test_a_key_in_use_is_written_once_an_hour(engine: Engine, cache: KeyCache) -> None:
    kid = keys.create_key(engine, "ci").kid
    assert _last_use(engine, cache, kid, START) == START
    assert _last_use(engine, cache, kid, START + HOUR - timedelta(seconds=1)) == START
    assert _last_use(engine, cache, kid, START + HOUR) == START + HOUR
    assert _last_use(engine, cache, kid, START) == START + HOUR  # a late write never replaces a newer time


def test_every_use_is_written_in_one_pass_but_not_in_one_transaction(
    engine: Engine, cache: KeyCache, three: list[str]
) -> None:
    steps: list[int | str] = []

    def wrote(_connection: Any, cursor: Any, _sql: str, _parameters: Any, context: Any, _many: bool) -> None:
        if context.isupdate:
            steps.append(cursor.rowcount)

    event.listen(engine, "after_cursor_execute", wrote)
    event.listen(engine, "commit", lambda _connection: steps.append("commit"))
    cache.note_uses(three)
    dormant._write_uses(engine, cache, START)
    assert steps == [2, "commit", 1, "commit"]
    assert _count(engine, "last_active_at") == 3


def test_keys_due_together_are_warned_about_and_disabled_over_several_passes(
    engine: Engine, cache: KeyCache, three: list[str]
) -> None:
    for day, column in ((83, "idle_warned_at"), (90, "disabled_at")):
        for changed in (2, 3):
            dormant.check_keys(engine, cache, START + _days(day))
            assert _count(engine, column) == changed
