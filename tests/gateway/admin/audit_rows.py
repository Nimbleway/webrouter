"""The audit table as the tests check it."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Engine, select

from web_router_gateway.storage.models import audit_event


def audit_rows(engine: Engine) -> list[dict[str, Any]]:
    """Every row, oldest first, with its delta decoded."""
    with engine.connect() as connection:
        rows = connection.execute(select(audit_event).order_by(audit_event.c.id)).mappings().all()
    return [{**row, "delta": json.loads(row["delta"] or "{}")} for row in rows]
