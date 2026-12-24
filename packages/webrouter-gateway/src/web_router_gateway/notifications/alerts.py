"""Raise an alert once per window, percentage and destination, and send each until it is accepted.

An alert is marked as sending, and that is committed, before the request goes out, so two replicas never
send it at once. Anything but an accepted answer puts it back to be tried again: a repeat costs less than
a missed alert. No transaction is open during a request, so a slow destination never holds a lock a
settlement needs.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from sqlalchemy import Connection, Update, exists, or_, select, update
from sqlalchemy.dialects import postgresql, sqlite

from web_router_gateway.budgets.settle import claimed
from web_router_gateway.notifications.destinations import Alert, Delivery, OpenDestination
from web_router_gateway.storage.events.writer import now_ms
from web_router_gateway.storage.models import budget_alerts as alerts
from web_router_gateway.storage.models import budget_windows as windows
from web_router_gateway.storage.models.alerts import COVERED, PENDING, SENDING, SENT

Send = Callable[[OpenDestination, Alert], Delivery]
# Far longer than a send normally takes: an alert still marked as sending after this was left by a stopped process.
ABANDONED_MS = 5 * 60 * 1000
# A charge can commit just after its period ends, and the Gateway may have been down when it did.
ENDED_SECONDS = 24 * 60 * 60
# PostgreSQL holds up a paid call on a budget while an alert for it is being inserted, so rows go in together.
# SQLite takes at most 32,766 values in a statement, and a row has four.
ROWS_PER_INSERT = 1000


def raise_alerts(connection: Connection, percents: Sequence[int], destinations: Sequence[str]) -> None:
    """Record each percentage newly reached in a period that is open or ended in the last day.

    Only the highest of a period is left to send. A lifetime has no end, so it is always open.
    """
    current = or_(windows.c.ends_at.is_(None), windows.c.ends_at > now_ms() // 1000 - ENDED_SECONDS)
    # A zero limit marks a window that only records spend. Ordered, so two replicas cannot deadlock.
    limited = (
        select(windows.c.id, windows.c.spent_micros, windows.c.limit_micros)
        .where(current, windows.c.limit_micros > 0)
        .order_by(windows.c.id)
    )
    raised = select(alerts.c.window_id, alerts.c.percent, alerts.c.destination).join(windows).where(current)
    dialect = postgresql if connection.dialect.name == "postgresql" else sqlite
    with connection.begin():
        connection.execute(_free_abandoned())
        known = {tuple(row) for row in connection.execute(raised)}
        rows = [
            {"window_id": window_id, "percent": percent, "destination": destination, "state": PENDING}
            for window_id, spent, limit in connection.execute(limited).all()
            for percent in percents
            if _reached(percent, spent, limit)
            for destination in destinations
            if (window_id, percent, destination) not in known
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
    same = (higher.c.window_id == alerts.c.window_id, higher.c.destination == alerts.c.destination)
    raised = exists().where(*same, higher.c.percent > alerts.c.percent)
    return update(alerts).where(alerts.c.state == PENDING, raised).values(state=COVERED)


def deliver(connection: Connection, destination: OpenDestination, send: Send, stopping: Callable[[], bool]) -> None:
    """Send this destination's pending alerts; one it rejects waits for the next round, and the rest go on."""
    for alert in _pending(connection, destination.id):
        if stopping():
            return
        if not _move(connection, alert, destination.id, PENDING, SENDING):
            continue  # another replica took it
        delivery = send(destination, alert)
        _move(connection, alert, destination.id, SENDING, SENT if delivery is Delivery.SENT else PENDING)
        if delivery is Delivery.UNAVAILABLE:
            return


def _pending(connection: Connection, destination: str) -> list[Alert]:
    """The alerts to send, without those a raised lifetime limit or a corrected charge has made untrue for now."""
    query = (
        select(
            windows.c.id,
            windows.c.budget_id,
            windows.c.period_start,
            alerts.c.percent,
            windows.c.spent_micros,
            windows.c.limit_micros,
        )
        .join(alerts, alerts.c.window_id == windows.c.id)
        .where(alerts.c.destination == destination, alerts.c.state == PENDING)
        .order_by(windows.c.id, alerts.c.percent)
    )
    with connection.begin():
        waiting = [Alert(*row) for row in connection.execute(query)]
    return [alert for alert in waiting if _reached(alert.percent, alert.spent_micros, alert.limit_micros)]


def _move(connection: Connection, alert: Alert, destination: str, before: str, after: str) -> bool:
    row = (alerts.c.window_id == alert.window_id, alerts.c.percent == alert.percent)
    guarded: Update = update(alerts).where(*row, alerts.c.destination == destination, alerts.c.state == before)
    with connection.begin():
        return claimed(connection, guarded.values(state=after, moved_at_ms=now_ms()))
