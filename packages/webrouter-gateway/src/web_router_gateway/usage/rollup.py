"""Count committed spend events into daily totals, each exactly once.

The cursor moves in the transaction that changes the totals, so an interrupted batch leaves both as
they were and the next run counts it again from the start.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Sequence
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import ColumnElement, Connection, FromClause, Row, Select, and_, case, func, select, update
from sqlalchemy.dialects import postgresql, sqlite

from web_router_gateway.budgets import SpendKind
from web_router_gateway.storage.models import attempt_events, event_outbox, spend_events, usage_cursor, usage_daily
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models.usage import UNRECORDED

CONSUMER = "usage_daily"
DEFAULT_BATCH = 500
_MS_PER_SECOND = 1000
_TOTALS = ("charges", "spent_micros", "assumed_charges", "assumed_micros")

_event = spend_events
_first = spend_events.alias("first_charge")
_DIMENSIONS = {
    "team_id": "team_id",
    "key_id": "key_id",
    "provider": "selected_backend",
    "method": "method",
    "outcome": "outcome",
}
"""Each dimension of a daily total and its spend event column; see also :func:`_recorded`."""

Bucket = tuple[date | str, ...]
"""A day, then its dimensions in order."""


def roll_up(connection: Connection, limit: int = DEFAULT_BATCH) -> int:
    """Count up to ``limit`` new outbox entries and return how many; 0 means the totals are up to date.

    ``connection`` must have no transaction open. Concurrent runs take turns on the cursor's row.
    """
    if limit < 1:  # an empty batch would read as "up to date"
        raise ValueError("limit must be at least 1")
    cursor = usage_cursor.c.name == CONSUMER
    with connection.begin():
        after = connection.execute(select(usage_cursor.c.position).where(cursor).with_for_update()).scalar_one()
        rows = connection.execute(_batch(after, limit)).all()
        if rows:
            _add(connection, rows)
            connection.execute(update(usage_cursor).where(cursor).values(position=rows[-1].position))
    return len(rows)


def catch_up(connection: Connection, limit: int = DEFAULT_BATCH) -> None:
    """Count every entry recorded before this call. Later ones may wait, so a busy Gateway cannot keep it running."""
    newest = _scalar(connection, select(func.max(event_outbox.c.position))) or 0
    position = select(usage_cursor.c.position).where(usage_cursor.c.name == CONSUMER)
    while _scalar(connection, position) < newest and roll_up(connection, limit):
        pass


def _scalar(connection: Connection, query: Select[Any]) -> Any:
    """One value, read in a transaction of its own: :func:`roll_up` needs none left open."""
    with connection.begin():
        return connection.execute(query).scalar_one()


def _batch(after: int, limit: int) -> Select[Any]:
    """The entries past ``after``; a correction comes with the assumed charge it replaces.

    A correction's event holds only the difference. The hold has the confirmed charge, which is right
    even when nobody recorded the first one.
    """
    is_correction = _event.c.kind == SpendKind.VERIFY.value
    corrected = and_(
        is_correction,
        _first.c.reservation_id == _event.c.reservation_id,
        _first.c.kind == SpendKind.SETTLE.value,
    )
    now = [_dimension(name, _recorded(_event, name), _recorded(_first, name)) for name in _DIMENSIONS]
    before = [_dimension(f"first_{name}", _recorded(_first, name)) for name in _DIMENSIONS]
    return (
        select(
            event_outbox.c.position,
            _event.c.kind,
            case((is_correction, holds.c.actual_micros), else_=_event.c.amount_micros).label("charged_micros"),
            _event.c.assumed,
            _event.c.occurred_at_ms,
            _first.c.amount_micros.label("first_micros"),
            _first.c.occurred_at_ms.label("first_at_ms"),
            *now,
            *before,
        )
        .join(_event, _event.c.id == event_outbox.c.event_id)
        .join(holds, holds.c.id == _event.c.reservation_id)
        .outerjoin(_first, corrected)
        .where(event_outbox.c.position > after)
        .order_by(event_outbox.c.position)
        .limit(limit)
    )


def _recorded(event: FromClause, name: str) -> ColumnElement[Any]:
    """The event's value for a dimension. With no backend that answered, the provider is the only one tried."""
    if name != "provider":
        return event.c[_DIMENSIONS[name]]
    tried = attempt_events.c.provider
    only = case((func.min(tried) == func.max(tried), func.min(tried)))
    attempted = select(only).where(attempt_events.c.spend_event_id == event.c.id).scalar_subquery()
    return func.coalesce(event.c[_DIMENSIONS[name]], attempted)


def _dimension(label: str, *sources: ColumnElement[Any]) -> ColumnElement[Any]:
    return func.coalesce(*sources, UNRECORDED).label(label)


def _changes(row: Row[Any]) -> Iterator[tuple[Bucket, tuple[int, int, int, int]]]:
    """What one entry adds to each bucket, as ``_TOTALS``. A release adds nothing: its hold was never sent.

    A correction takes the assumed charge out of its bucket and counts the confirmed one on the same
    day, still as one charge when the confirmed amount is 0. Recovery knows no team or key, so the two
    buckets differ when a late settlement names them.
    """
    if row.kind == SpendKind.RELEASE.value:
        return
    charged = row.charged_micros
    if row.first_at_ms is None:
        charge = (1, 0, 1, charged) if row.assumed else (1, charged, 0, 0)
        yield _bucket(row, _day(row.occurred_at_ms)), charge
        return
    day = _day(row.first_at_ms)
    yield _bucket(row, day, "first_"), (-1, 0, -1, -row.first_micros)
    yield _bucket(row, day), (1, charged, 0, 0)


def _bucket(row: Row[Any], day: date, prefix: str = "") -> Bucket:
    return day, *(getattr(row, prefix + name) for name in _DIMENSIONS)


def _day(at_ms: int) -> date:
    return datetime.fromtimestamp(at_ms // _MS_PER_SECOND, UTC).date()


def _add(connection: Connection, rows: Sequence[Row[Any]]) -> None:
    """Add the batch's sums to the stored totals, one upsert per bucket."""
    sums: defaultdict[Bucket, list[int]] = defaultdict(lambda: [0] * len(_TOTALS))
    for row in rows:
        for bucket, change in _changes(row):
            sums[bucket] = [a + b for a, b in zip(sums[bucket], change, strict=True)]
    if not sums:  # only releases
        return
    names = ("day", *_DIMENSIONS, *_TOTALS)
    values = [dict(zip(names, (*bucket, *total), strict=True)) for bucket, total in sums.items()]
    dialect = postgresql if connection.dialect.name == "postgresql" else sqlite
    new = dialect.insert(usage_daily)
    added = {name: usage_daily.c[name] + new.excluded[name] for name in _TOTALS}
    connection.execute(new.on_conflict_do_update(index_elements=[*usage_daily.primary_key], set_=added), values)
