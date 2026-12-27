"""The deployment's one time zone for budget periods: gateway.yaml's when it sets one, else the stored one, else UTC."""

from __future__ import annotations

from sqlalchemy import Connection, select, update

from web_router_gateway.storage.models import META_ROW, meta

DEFAULT_TIMEZONE = "UTC"


def budget_timezone(connection: Connection, configured: str | None) -> str:
    """The zone new windows open in; ``configured`` is ``budgets.timezone`` from gateway.yaml, which wins."""
    if configured is not None:
        return configured
    stored = connection.execute(select(meta.c.budget_timezone).where(meta.c.id == META_ROW)).scalar_one()
    return DEFAULT_TIMEZONE if stored is None else str(stored)


def store_timezone(connection: Connection, zone: str) -> None:
    """Change the stored zone, in the caller's transaction; windows already open keep the end they have."""
    connection.execute(update(meta).where(meta.c.id == META_ROW).values(budget_timezone=zone))
