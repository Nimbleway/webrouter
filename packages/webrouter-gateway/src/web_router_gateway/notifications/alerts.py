"""Raise an alert once per window, percentage and destination, and hand each over at most once.

An alert is marked as sending, and that is committed, before the request goes out. So a crash, a second
replica or an unknown result never sends it twice. Only a refusal puts it back to be tried again. No
transaction is open during a request, so a slow destination never holds a lock a settlement needs.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from sqlalchemy import Connection, Update, select, update
from sqlalchemy.dialects import postgresql, sqlite

from web_router_gateway.budgets.settle import claimed
from web_router_gateway.notifications.destinations import Alert, Delivery, OpenDestination
from web_router_gateway.storage.models import budget_alerts as alerts
from web_router_gateway.storage.models import budget_reservation_windows as links
from web_router_gateway.storage.models import budget_windows as windows
from web_router_gateway.storage.models import spend_events
from web_router_gateway.storage.models.alerts import PENDING, SENDING, SENT

Send = Callable[[OpenDestination, Alert], Delivery]


def raise_alerts(connection: Connection, percents: Sequence[int], destinations: Sequence[str], since_ms: int) -> None:
    """Record every percentage reached by a window that was charged since ``since_ms``."""
    recent = (
        select(links.c.window_id)
        .join(spend_events, spend_events.c.reservation_id == links.c.reservation_id)
        .where(spend_events.c.occurred_at_ms >= since_ms, spend_events.c.amount_micros > 0)
    )
    # A zero limit marks a window that only records spend. Ordered, so two replicas cannot deadlock.
    touched = (
        select(windows.c.id, windows.c.spent_micros, windows.c.limit_micros)
        .where(windows.c.id.in_(recent), windows.c.limit_micros > 0)
        .order_by(windows.c.id)
    )
    dialect = postgresql if connection.dialect.name == "postgresql" else sqlite
    with connection.begin():
        rows = [
            {"window_id": window_id, "percent": percent, "destination": destination, "state": PENDING}
            for window_id, spent, limit in connection.execute(touched).all()
            for percent in percents
            if spent * 100 >= limit * percent
            for destination in destinations
        ]
        if rows:
            connection.execute(dialect.insert(alerts).on_conflict_do_nothing(), rows)


def deliver(connection: Connection, destination: OpenDestination, send: Send, stopping: Callable[[], bool]) -> None:
    """Send this destination's pending alerts; the first failure ends the round, so a round loses one at most."""
    for alert in _pending(connection, destination.id):
        if stopping():
            return
        if not _move(connection, alert, destination.id, PENDING, SENDING):
            continue  # another replica took it
        delivery = send(destination, alert)
        if delivery is Delivery.REFUSED:
            _move(connection, alert, destination.id, SENDING, PENDING)
        if delivery is not Delivery.SENT:
            return
        _move(connection, alert, destination.id, SENDING, SENT)


def _pending(connection: Connection, destination: str) -> list[Alert]:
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
        return [Alert(*row) for row in connection.execute(query)]


def _move(connection: Connection, alert: Alert, destination: str, before: str, after: str) -> bool:
    row = (alerts.c.window_id == alert.window_id, alerts.c.percent == alert.percent)
    guarded: Update = update(alerts).where(*row, alerts.c.destination == destination, alerts.c.state == before)
    with connection.begin():
        return claimed(connection, guarded.values(state=after))
