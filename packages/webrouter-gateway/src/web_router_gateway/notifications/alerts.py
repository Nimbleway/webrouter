"""Raise an alert once per window, percentage and destination, and send each until it is accepted.

An alert is marked as sending, and that is committed, before the request goes out, so two replicas never
send it at once. Anything but an accepted answer puts it back to be tried again: a repeat costs less than
a missed alert. No transaction is open during a request, so a slow destination never holds a lock a
settlement needs.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from sqlalchemy import ColumnElement, Connection, Update, exists, or_, select, update
from sqlalchemy.dialects import postgresql, sqlite

from web_router_gateway.budgets.settle import claimed
from web_router_gateway.notifications.destinations import Alert, Delivery, OpenDestination
from web_router_gateway.storage.events.writer import now_ms
from web_router_gateway.storage.models import budget_alerts as alerts
from web_router_gateway.storage.models import budget_reservation_windows as links
from web_router_gateway.storage.models import budget_windows as windows
from web_router_gateway.storage.models import spend_events
from web_router_gateway.storage.models.alerts import COVERED, PENDING, SENDING, SENT

Send = Callable[[OpenDestination, Alert], Delivery]
# Far longer than one send takes: an alert still marked as sending after this was left by a stopped process.
ABANDONED_MS = 5 * 60 * 1000


def raise_alerts(
    connection: Connection,
    percents: Sequence[int],
    destinations: Sequence[str],
    since_ms: int,
    *,
    unended: bool = False,
) -> None:
    """Record every percentage reached by a window charged since ``since_ms``; only the highest is left to send.

    Spend events find those windows by index. ``unended`` adds every window whose period had not ended by
    ``since_ms``, a lifetime included, however long ago it was charged.
    """
    recent = (
        select(links.c.window_id)
        .join(spend_events, spend_events.c.reservation_id == links.c.reservation_id)
        .where(spend_events.c.occurred_at_ms >= since_ms, spend_events.c.amount_micros > 0)
    )
    wanted: ColumnElement[bool] = windows.c.id.in_(recent)
    if unended:
        wanted = or_(wanted, windows.c.ends_at.is_(None), windows.c.ends_at > since_ms // 1000)
    # A zero limit marks a window that only records spend. Ordered, so two replicas cannot deadlock.
    touched = (
        select(windows.c.id, windows.c.spent_micros, windows.c.limit_micros)
        .where(wanted, windows.c.limit_micros > 0)
        .order_by(windows.c.id)
    )
    dialect = postgresql if connection.dialect.name == "postgresql" else sqlite
    with connection.begin():
        connection.execute(_free_abandoned())
        rows = [
            {"window_id": window_id, "percent": percent, "destination": destination, "state": PENDING}
            for window_id, spent, limit in connection.execute(touched).all()
            for percent in percents
            if _reached(percent, spent, limit)
            for destination in destinations
        ]
        if rows:
            connection.execute(dialect.insert(alerts).on_conflict_do_nothing(), rows)
            connection.execute(_cover_lower())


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
