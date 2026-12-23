"""Preserve the audit action list and pagination cursor as separate query fields."""

from __future__ import annotations

from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.plan import plan_endpoint


def test_humanless_audit_filters() -> None:
    catalog = builtin_catalog()
    endpoint = catalog.endpoint("humanless.audit.list")
    params = {"action": "message.received,message.read", "source": "mcp", "cursor": "next-page"}

    plan = plan_endpoint(catalog.vendor("humanless"), endpoint, params)

    assert dict(plan.query) == params
