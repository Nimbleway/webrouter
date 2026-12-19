"""The Gateway's tables, one module per domain, all on one :data:`metadata`.

A domain adds its module here and an Alembic revision that creates the same tables;
``tests/gateway/storage/test_migrations.py`` fails when the two disagree.
"""

from __future__ import annotations

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.budgets import budget_reservation_windows, budget_reservations, budget_windows
from web_router_gateway.storage.models.key_budgets import key_budgets
from web_router_gateway.storage.models.keys import admin_key, virtual_key
from web_router_gateway.storage.models.meta import META_ROW, meta

__all__ = [
    "META_ROW",
    "admin_key",
    "budget_reservation_windows",
    "budget_reservations",
    "budget_windows",
    "key_budgets",
    "meta",
    "metadata",
    "virtual_key",
]
