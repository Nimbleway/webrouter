"""The Gateway's SQL storage: SQLAlchemy Core over SQLite (WAL, one owning process) or PostgreSQL.

:func:`open_store` resolves ``database.url`` (default: SQLite in the data folder), takes the SQLite
owner lock, runs Alembic when asked, and refuses a schema this binary cannot serve.
"""

from __future__ import annotations

from web_router_gateway.storage.compat import MIN_SCHEMA_VERSION, SCHEMA_VERSION, SchemaState
from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.store import Store, open_store
from web_router_gateway.storage.url import database_url

__all__ = [
    "MIN_SCHEMA_VERSION",
    "SCHEMA_VERSION",
    "GatewayStoreError",
    "SchemaState",
    "Store",
    "database_url",
    "open_store",
]
