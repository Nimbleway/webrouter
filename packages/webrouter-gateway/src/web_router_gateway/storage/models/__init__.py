"""The Gateway's tables, one module per domain, all on one :data:`metadata`.

A domain adds its module here and an Alembic revision that creates the same tables;
``tests/gateway/storage/test_migrations.py`` fails when the two disagree.
"""

from __future__ import annotations

from web_router_gateway.storage.models.audit import audit_event
from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.budgets import budget_reservation_windows, budget_reservations, budget_windows
from web_router_gateway.storage.models.claims import request_claim
from web_router_gateway.storage.models.credentials import KEY_CHECK_ROW, master_key_check, vendor_credential
from web_router_gateway.storage.models.events import access_events, attempt_events, event_outbox, spend_events
from web_router_gateway.storage.models.key_budgets import key_budgets
from web_router_gateway.storage.models.keys import admin_key, virtual_key
from web_router_gateway.storage.models.members import member_key
from web_router_gateway.storage.models.meta import META_ROW, meta
from web_router_gateway.storage.models.prices import price_overrides
from web_router_gateway.storage.models.teams import service_account, team, team_member
from web_router_gateway.storage.models.usage import usage_cursor, usage_daily

__all__ = [
    "KEY_CHECK_ROW",
    "META_ROW",
    "access_events",
    "admin_key",
    "attempt_events",
    "audit_event",
    "budget_reservation_windows",
    "budget_reservations",
    "budget_windows",
    "event_outbox",
    "key_budgets",
    "master_key_check",
    "member_key",
    "meta",
    "metadata",
    "price_overrides",
    "request_claim",
    "service_account",
    "spend_events",
    "team",
    "team_member",
    "usage_cursor",
    "usage_daily",
    "vendor_credential",
    "virtual_key",
]
