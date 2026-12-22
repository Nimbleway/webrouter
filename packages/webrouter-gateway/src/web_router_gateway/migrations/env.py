"""Alembic's entry point for the Gateway: run on the connection :mod:`..storage.migrate` hands it.

That connection is already inside the migration's transaction, under its lock, so this file only
points Alembic at the Gateway's tables.
"""

from __future__ import annotations

from alembic import context

from web_router_gateway.storage.models import metadata

connection = context.config.attributes.get("connection")
if connection is None or context.is_offline_mode():
    raise RuntimeError("run Gateway migrations through `webrouter-gateway migrate`, not the alembic command")
context.configure(
    connection=connection,
    target_metadata=metadata,
    render_as_batch=connection.dialect.name == "sqlite",  # SQLite alters a table by copying it
    compare_type=True,
)
with context.begin_transaction():
    context.run_migrations()
