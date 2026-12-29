"""``meta``: one row saying which schema the database holds and which binaries may serve it."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Column, DateTime, Integer, String, Table

from web_router_gateway.storage.models.base import metadata

META_ROW = 1

meta = Table(
    "meta",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    # Raised by every migration, so a binary can tell how far the database has moved.
    Column("schema_version", Integer, nullable=False),
    # The oldest Gateway release that can still serve this schema; raised only by a breaking change.
    Column("min_app_version", String(64), nullable=False),
    # Bumped by the admin surfaces when stored configuration changes, so replicas can reload it.
    Column("config_version", Integer, nullable=False, server_default="0"),
    # The time zone budget periods follow when gateway.yaml sets none; NULL is UTC.
    Column("budget_timezone", String(64), nullable=True),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(f"id = {META_ROW}", name="single_row"),
)
