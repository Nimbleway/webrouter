"""Price overrides: an operator's own price for one method on one backend, in place of the list price.

Each call to the Gateway keeps the prices it started with (:mod:`web_router_gateway.execution.prices`), so a change
here reaches later calls only.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy import Connection, Engine, insert, select

from web_router import registry
from web_router.constants import DELEGATING_PROVIDERS
from web_router.registry_answer import available_answer_providers
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.admin.price_amount import kept_price
from web_router_gateway.api.constants import LOCAL_FETCH_BACKENDS
from web_router_gateway.execution.prices import newest_rows, version_of
from web_router_gateway.storage.engine import transaction
from web_router_gateway.storage.models import META_ROW, meta, price_overrides

BACKENDS: Mapping[str, Callable[[], list[str]]] = {
    "search": registry.available_providers,
    "extract": registry.available_extract_providers,
    "answer": available_answer_providers,
    "live_data": registry.available_live_data_providers,
}
"""The backends of each method the Gateway serves."""
NEVER_PRICED = DELEGATING_PROVIDERS | LOCAL_FETCH_BACKENDS
"""``auto`` and ``max``, whose backends are each priced on their own, and those the Gateway never runs."""

# What was sent is never repeated: a mistyped value could be a pasted secret.
MSG_BAD_METHOD = "a price is set for one of: " + ", ".join(BACKENDS)
MSG_BAD_BACKEND = "that method has no such backend; it is one of: {known}"


def list_prices(engine: Engine | Connection) -> dict[str, Any]:
    """Every override in force, and the version a call that starts now is priced at."""
    with transaction(engine) as connection:
        rows = newest_rows(connection)
    items = [
        {"method": row.method, "backend": row.backend, "price_usd": row.price_usd}
        for row in rows
        if row.price_usd is not None
    ]
    return {"version": version_of(rows), "items": items}


def set_price(engine: Engine | Connection, method: str, backend: str, price_usd: str) -> dict[str, Any]:
    """Charge ``price_usd`` for each unit of ``method`` on ``backend`` at its default mode, listed or not."""
    return _add(engine, method, backend, kept_price(price_usd))


def clear_price(engine: Engine | Connection, method: str, backend: str) -> dict[str, Any]:
    """Go back to the list price, or to the ``unpriced`` policy where the list has none."""
    return _add(engine, method, backend, None)


def _add(engine: Engine | Connection, method: str, backend: str, price: str | None) -> dict[str, Any]:
    if method not in BACKENDS:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_METHOD)
    known = [name for name in BACKENDS[method]() if name not in NEVER_PRICED]
    if backend not in known:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_BACKEND.format(known=", ".join(known)))
    # One writer at a time: PostgreSQL gives a row its id before the commit, and a call that read a later edit
    # without an earlier one would record a version whose prices then change.
    with transaction(engine) as connection:
        connection.execute(select(meta.c.id).where(meta.c.id == META_ROW).with_for_update())
        row = {"method": method, "backend": backend, "price_usd": price}
        connection.execute(insert(price_overrides).values(**row))
        return list_prices(connection)
