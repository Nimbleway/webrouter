"""The prices a call runs under: the library's list, with the operator's stored overrides in place of its own.

Each call reads them once, as it starts, and keeps that snapshot for its plan, its holds and its charges, so an edit
reaches later calls only. Nothing is cached: an edit applies to the next call on every process.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection, Engine, Row, func, select
from sqlalchemy.exc import SQLAlchemyError

from web_router.routing import PriceSnapshot
from web_router.routing.price_snapshot import PriceKey, list_version
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.storage.models import price_overrides


def newest_rows(connection: Connection) -> Sequence[Row[Any]]:
    """The newest row of each method and backend ever overridden, a cleared one (no price) included."""
    newest = select(func.max(price_overrides.c.id)).group_by(price_overrides.c.method, price_overrides.c.backend)
    order = price_overrides.c.method, price_overrides.c.backend
    query = select(price_overrides).where(price_overrides.c.id.in_(newest)).order_by(*order)
    rows: Sequence[Row[Any]] = connection.execute(query).all()
    return rows


def version_of(rows: Sequence[Row[Any]]) -> str:
    """The list's version, and the id of the last edit once there is one: ``list-3fa9c1d2e4b5.17``."""
    return f"{list_version()}.{max(row.id for row in rows)}" if rows else list_version()


def stored_prices(engine: Engine) -> PriceSnapshot:
    """The prices in force now; blocks on the store.

    Raises:
        ExecutionError: the store cannot be read. The call is refused: at list price it could be charged wrongly.
    """
    try:
        with engine.connect() as connection:
            rows = newest_rows(connection)
    except SQLAlchemyError as error:
        raise ExecutionError(ExecutionCode.BUDGET_STORE_UNAVAILABLE) from error
    overrides: dict[PriceKey, float] = {
        (row.method, row.backend, None): float(row.price_usd) for row in rows if row.price_usd is not None
    }
    return PriceSnapshot(version=version_of(rows), overrides=overrides)
