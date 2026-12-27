"""Raise an alert once per window, percentage, limit and destination, and send each until it is accepted.

An alert is marked as sending, and that is committed, before the request goes out, so two replicas never
send it at once. Anything but an accepted answer puts it back to be tried again: a repeat costs less than
a missed alert. No connection is held during a request, so a slow destination never keeps one, or a
lock, that a paid call needs.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from sqlalchemy import Engine, Update, and_, exists, or_, select, update
from sqlalchemy.dialects import postgresql, sqlite

from web_router_gateway.budgets.settle import claimed
from web_router_gateway.notifications.destinations import Alert, Delivery, OpenDestination
from web_router_gateway.storage.events.writer import now_ms
from web_router_gateway.storage.models import budget_alerts as alerts
from web_router_gateway.storage.models import budget_windows as windows
from web_router_gateway.storage.models.alerts import COVERED, PENDING, SENDING, SENT
from web_router_gateway.storage.models.key_budgets import still_set

Send = Callable[[OpenDestination, Alert], Delivery]
# Far longer than a send normally takes: an alert still marked as sending after this was left by a stopped process.
ABANDONED_MS = 5 * 60 * 1000
# A charge can commit just after its period ends, and the Gateway may have been down when it did.
ENDED_SECONDS = 24 * 60 * 60
# PostgreSQL holds up a paid call on a budget while an alert for it is being inserted, so rows go in together.
# SQLite takes at most 32,766 values in a statement, and a row has five.
ROWS_PER_INSERT = 1000


def raise_alerts(engine: Engine, percents: Sequence[int], destinations: Sequence[str]) -> None:
    """Record each percentage newly reached in a period that is open or ended in the last day.

    Only the highest of a period is left to send. A lifetime has no end, so it is always open.
    """
    current = or_(windows.c.ends_at.is_(None), windows.c.ends_at > now_ms() // 1000 - ENDED_SECONDS)
    # A zero limit marks a window that only records spend. Ordered, so two replicas cannot deadlock.
    limited = (
        select(windows.c.id, windows.c.spent_micros, windows.c.limit_micros)
        .where(current, windows.c.limit_micros > 0, still_set(windows.c.budget_id))
        .order_by(windows.c.id)
    )
    raised = select(alerts.c.window_id, alerts.c.percent, alerts.c.limit_micros, alerts.c.destination)
    raised = raised.join(windows).where(current)
    dialect = postgresql if engine.dialect.name == "postgresql" else sqlite
    with engine.begin() as connection:
        connection.execute(_free_abandoned())
        known = {tuple(row) for row in connection.execute(raised)}
        rows = [
            {"window_id": window_id, "percent": percent, "limit_micros": limit, "destination": name, "state": PENDING}
            for window_id, spent, limit in connection.execute(limited).all()
            for percent in percents
            if _reached(percent, spent, limit)
            for name in destinations
            if (window_id, percent, limit, name) not in known
        ]
        for start in range(0, len(rows), ROWS_PER_INSERT):
            batch = rows[start : start + ROWS_PER_INSERT]
            connection.execute(dialect.insert(alerts).values(batch).on_conflict_do_nothing())
        connection.execute(_cover_lower())  # every round: an older, lower alert may have come back from a failed send


def _reached(percent: int, spent: int, limit: int) -> bool:
    return spent * 100 >= limit * percent


def _free_abandoned() -> Update:
    left = (alerts.c.state == SENDING, alerts.c.moved_at_ms < now_ms() - ABANDONED_MS)
    return update(alerts).where(*left).values(state=PENDING)


def _cover_lower() -> Update:
    """Nobody needs "50%" once "100%" is raised, also when the lower one is still waiting for a retry."""
    higher = alerts.alias()
    same = [higher.c[name] == alerts.c[name] for name in ("window_id", "limit_micros", "destination")]
    raised = exists().where(*same, higher.c.percent > alerts.c.percent)
    return update(alerts).where(alerts.c.state == PENDING, raised).values(state=COVERED)


def deliver(engine: Engine, destination: OpenDestination, send: Send, stopping: Callable[[], bool]) -> None:
    """Send this destination's pending alerts; one it rejects waits for the next round, and the rest go on."""
    for alert in _pending(engine, destination.id):
        if stopping():
            return
        if not _move(engine, alert, destination.id, PENDING, SENDING):
            continue  # another replica took it, or its budget was removed or got another limit
        delivery = send(destination, alert)
        _move(engine, alert, destination.id, SENDING, SENT if delivery is Delivery.SENT else PENDING)
        if delivery is Delivery.UNAVAILABLE:
            return


def _pending(engine: Engine, destination: str) -> list[Alert]:
    """The alerts to send, without those for an earlier limit or that a corrected charge has made untrue for now."""
    query = (
        select(
            windows.c.id,
            windows.c.budget_id,
            windows.c.period_start,
            alerts.c.percent,
            windows.c.spent_micros,
            windows.c.limit_micros,
        )
        .join(alerts, and_(alerts.c.window_id == windows.c.id, alerts.c.limit_micros == windows.c.limit_micros))
        .where(alerts.c.destination == destination, alerts.c.state == PENDING)
        .order_by(windows.c.id, alerts.c.percent)
    )
    with engine.begin() as connection:
        waiting = [Alert(*row) for row in connection.execute(query)]
    return [alert for alert in waiting if _reached(alert.percent, alert.spent_micros, alert.limit_micros)]


def _move(engine: Engine, alert: Alert, destination: str, before: str, after: str) -> bool:
    judged = (alerts.c.percent == alert.percent, alerts.c.limit_micros == alert.limit_micros)
    row = (alerts.c.window_id == alert.window_id, *judged, alerts.c.destination == destination)
    guarded: Update = update(alerts).where(*row, alerts.c.state == before)
    if after == SENDING:
        unchanged = (windows.c.id == alert.window_id, windows.c.limit_micros == alert.limit_micros)
        guarded = guarded.where(exists().where(*unchanged, still_set(windows.c.budget_id)))
    with engine.begin() as connection:
        return claimed(connection, guarded.values(state=after, moved_at_ms=now_ms()))
