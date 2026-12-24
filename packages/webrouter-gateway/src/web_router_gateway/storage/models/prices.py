"""``price_overrides``: what an operator charges for a backend's method in place of its list price.

Rows are only ever added. The newest row of a method and backend is its price now, and one with no price puts the
list price back, so a price version names the same prices for good.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, String, Table

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.events import NAME

price_overrides = Table(
    "price_overrides",
    metadata,
    # SQLite numbers rows only for INTEGER PRIMARY KEY.
    Column("id", BigInteger().with_variant(Integer(), "sqlite"), primary_key=True, autoincrement=True),
    Column("method", String(NAME), nullable=False),
    Column("backend", String(NAME), nullable=False),
    # US dollars in the price list's own unit, as decimal text: a list price can be finer than a micro-dollar.
    Column("price_usd", String(32), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_price_overrides_method_backend_id", "method", "backend", "id"),
)
