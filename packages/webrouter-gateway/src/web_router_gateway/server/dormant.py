"""Warn about a virtual key that has gone unused for 83 days, and disable it a week later, at 90.

A key's idle time runs from its last accepted call or re-enabling, or from its creation when it has had neither. The
key cache notes accepted keys in memory, so no call waits for this worker, and a pass a minute writes them down first,
each key at most once an hour. So the stored time can be up to an hour before the last call, or after it by the pass's
own delay, and a process that stops forgets its last minute of uses. A key is disabled only a week after its warning, so
one that crossed day 90 while the Gateway was down still gets its week. No transaction changes more than :data:`BATCH`
keys, so none is long. A pass writes every use, but further keys due for a warning or disabling wait for the next one.
Every statement checks the row again as it writes, so several Gateways on one database warn and disable once. One of
them can still disable a key whose first call in 90 days reached another less than a minute before.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Column, ColumnElement, Connection, Engine, Row, func, or_, select, update

from web_router_gateway.auth import KeyCache
from web_router_gateway.auth.records import bump
from web_router_gateway.budgets.settle import claimed
from web_router_gateway.periodic import every
from web_router_gateway.server.constants import DORMANT_INTERVAL_SECONDS
from web_router_gateway.storage.models import virtual_key

WARN_DAYS, DISABLE_DAYS = 83, 90
NOTICE = timedelta(days=DISABLE_DAYS - WARN_DAYS)
USE_STEP = timedelta(hours=1)
BATCH = 1_000
MSG_WARNED = (
    f"key %r (key id %s, team %s) has not been used for {WARN_DAYS} days and will be disabled in {NOTICE.days} days; "
    "a call with it, or enabling it again, keeps it"
)
MSG_DISABLED = f"disabled key %r (key id %s, team %s), which has not been used for {DISABLE_DAYS} days"

log = logging.getLogger(__name__)


async def disable_dormant_keys(engine: Engine, cache: KeyCache) -> None:
    """Run a pass every :data:`DORMANT_INTERVAL_SECONDS`, until cancelled."""
    await every(DORMANT_INTERVAL_SECONDS, check_keys, engine, cache, what="check for unused keys")


def check_keys(engine: Engine, cache: KeyCache, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    _write_uses(engine, cache, now)  # first: if it fails, the pass ends before it can disable a key in use
    idle_since = func.coalesce(virtual_key.c.last_active_at, virtual_key.c.created_at)
    # One transaction each, so every write to several keys locks them in key id order and two Gateways cannot deadlock.
    with engine.begin() as connection:
        warned = _mark(connection, virtual_key.c.idle_warned_at, now, idle_since <= now - timedelta(days=WARN_DAYS))
    for key in warned:
        log.warning(MSG_WARNED, key.alias, key.kid, key.team)
    with engine.begin() as connection:
        disabled = _mark(connection, virtual_key.c.disabled_at, now, virtual_key.c.idle_warned_at <= now - NOTICE)
        if disabled:
            bump(connection)
    for key in disabled:
        log.warning(MSG_DISABLED, key.alias, key.kid, key.team)


def _write_uses(engine: Engine, cache: KeyCache, now: datetime) -> None:
    kids = sorted(cache.take_uses())
    try:
        for start in range(0, len(kids), BATCH):
            with engine.begin() as connection:
                _write_batch(connection, kids[start : start + BATCH], now)
    except Exception:
        cache.note_uses(kids)
        raise


def _write_batch(connection: Connection, kids: list[str], now: datetime) -> None:
    """Store ``now`` for each key not written in the past hour, as a warned one never was. Locks in key id order."""
    key = virtual_key.c
    stale = or_(key.last_active_at.is_(None), key.last_active_at <= now - USE_STEP)
    locked = select(key.kid).where(key.kid.in_(kids), stale).order_by(key.kid).with_for_update()
    if due := connection.execute(locked).scalars().all():
        used = update(virtual_key).where(key.kid.in_(due))
        connection.execute(used.values(last_active_at=now, idle_warned_at=None))


def _mark(
    connection: Connection, column: Column[datetime], now: datetime, due: ColumnElement[bool]
) -> list[Row[Any, Any, Any]]:
    """Set ``column`` on up to :data:`BATCH` live keys that are ``due`` and have it empty; return those it set."""
    key = virtual_key.c
    open_to = (due, column.is_(None), key.disabled_at.is_(None), key.deleted_at.is_(None))
    first = select(key.kid, key.alias, key.team).where(*open_to).order_by(key.kid).limit(BATCH)
    found = connection.execute(first).all()
    return [
        row
        for row in found
        if claimed(connection, update(virtual_key).where(key.kid == row.kid, *open_to).values({column: now}))
    ]
