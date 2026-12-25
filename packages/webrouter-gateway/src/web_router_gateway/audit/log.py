"""Read the audit log, newest first: the same filters for the admin API and the ``admin audit`` command."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, RowMapping, select

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.auth.records import utc
from web_router_gateway.storage.models import audit_event

DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
FILTERS = {
    "team": "changes to this team",
    "actor": "changes by this name; operator is the commands, or an admin key made without --actor",
    "action": "one action, such as key.create",
    "since": "from this ISO 8601 time on (UTC unless it names a zone)",
    "until": "before this ISO 8601 time",
    "limit": f"how many rows, 1 to {MAX_LIMIT} (default: {DEFAULT_LIMIT})",
}
"""Each filter, and its help text on the command line."""
_COLUMNS = {"team": audit_event.c.team, "actor": audit_event.c.actor_name, "action": audit_event.c.action}
MSG_BAD_TIME = "since and until are ISO 8601 times, such as 2026-01-31 or 2026-01-31T09:00:00Z"
MSG_BAD_LIMIT = f"limit is a whole number from 1 to {MAX_LIMIT}"
MSG_BAD_TEXT = "a filter holds printable characters only"


def read_log(engine: Engine, filters: Mapping[str, str]) -> list[dict[str, Any]]:
    """The newest rows that match every one of ``filters``, named in :data:`FILTERS`."""
    row = audit_event.c
    query = select(audit_event).order_by(row.at.desc(), row.id.desc()).limit(_limit(filters.get("limit")))
    for name, column in _COLUMNS.items():
        if name in filters:
            if not filters[name].isprintable():  # PostgreSQL refuses some of these as text
                raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_TEXT)
            query = query.where(column == filters[name])
    if "since" in filters:
        query = query.where(row.at >= _moment(filters["since"]))
    if "until" in filters:
        query = query.where(row.at < _moment(filters["until"]))
    with engine.connect() as connection:
        return [_view(found) for found in connection.execute(query).mappings()]


def _view(row: RowMapping) -> dict[str, Any]:
    at = utc(row["at"])
    assert at is not None  # the column is NOT NULL
    return {
        # Z, not +00:00: a "+" copied into a query string means a space.
        "at": at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "actor": {name: row[f"actor_{name}"] for name in ("kind", "key_id", "name")},
        **{name: row[name] for name in ("action", "team", "target", "target_key_id")},
        "delta": json.loads(row["delta"] or "{}"),
        "outcome": row["outcome"],
    }


def _moment(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text)
        return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    except (ValueError, OverflowError):  # overflow: a zone shift past year 1 or 9999
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_TIME) from None


def _limit(text: str | None) -> int:
    try:
        limit = DEFAULT_LIMIT if text is None else int(text)
    except ValueError:
        limit = 0
    if not 1 <= limit <= MAX_LIMIT:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_LIMIT)
    return limit
