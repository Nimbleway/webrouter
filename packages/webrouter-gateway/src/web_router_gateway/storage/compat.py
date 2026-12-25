"""Whether this binary may serve a database, and the ``meta`` row each migration writes to say so.

Two numbers decide it. ``schema_version`` must be at least :data:`MIN_SCHEMA_VERSION`, the oldest
schema this binary can run on; a newer schema is fine, since migrations add before they remove.
``min_app_version`` must not be newer than the running binary: a migration raises it only once the
previous release can no longer serve the schema. Each refusal says which command or upgrade fixes it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from packaging.version import InvalidVersion, Version
from sqlalchemy import Connection, DateTime, Integer, String, column, insert, inspect, select, table, update

from web_router_gateway._version import __version__
from web_router_gateway.constants import PROG
from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.models import META_ROW, meta

# The schema the newest migration in this binary writes; tests check it matches the Alembic head.
SCHEMA_VERSION = 10
# The oldest schema this binary can serve. Raise it with a migration this binary needs.
MIN_SCHEMA_VERSION = 10

MSG_EMPTY = f"the database holds no Gateway schema yet: run `{PROG} migrate` to create it"
MSG_OLD_SCHEMA = (
    "the database schema is version {found}, and {prog} {app} needs version {needed} or later: "
    f"back up the database, then run `{PROG} migrate`"
)
MSG_OLD_APP = (
    "the database was migrated for {prog} {needed} or later, and this is {app}: "
    "upgrade {prog} to that release or later; do not downgrade the schema"
)
MSG_BAD_ROW = "the database's meta table is not the Gateway's: restore it from a backup"

# The columns a migration stamps, frozen here so an old revision keeps working as ``meta`` grows.
_STAMPED = table(
    "meta",
    column("id", Integer),
    column("schema_version", Integer),
    column("min_app_version", String),
    column("config_version", Integer),
    column("updated_at", DateTime(timezone=True)),
)


@dataclass(frozen=True)
class SchemaState:
    schema_version: int
    min_app_version: str


def read_state(connection: Connection) -> SchemaState | None:
    """The ``meta`` row, or ``None`` on a database no migration has touched."""
    if not inspect(connection).has_table(meta.name):
        return None
    # Only the columns every schema has: this must also read a database older than this binary's tables.
    stamped = select(_STAMPED.c.schema_version, _STAMPED.c.min_app_version).where(_STAMPED.c.id == META_ROW)
    row = connection.execute(stamped).one_or_none()
    if row is None:  # every migration writes the row in the transaction that creates the table
        raise GatewayStoreError(MSG_BAD_ROW)
    return SchemaState(row.schema_version, row.min_app_version)


def check(state: SchemaState | None, app_version: str = __version__) -> SchemaState:
    """Return ``state`` when this binary may serve it; otherwise raise with the fix."""
    if state is None:
        raise GatewayStoreError(MSG_EMPTY)
    if state.schema_version < MIN_SCHEMA_VERSION:
        raise GatewayStoreError(
            MSG_OLD_SCHEMA.format(found=state.schema_version, prog=PROG, app=app_version, needed=MIN_SCHEMA_VERSION)
        )
    try:
        needed = Version(state.min_app_version)
    except InvalidVersion:
        raise GatewayStoreError(MSG_BAD_ROW) from None
    if Version(app_version) < needed:
        raise GatewayStoreError(MSG_OLD_APP.format(prog=PROG, needed=needed, app=app_version))
    return state


def stamp(connection: Connection, schema_version: int, min_app_version: str) -> None:
    """Record a migration's versions; every revision calls it last, inside its own transaction."""
    Version(min_app_version)  # a typo here would lock every binary out
    values = {"schema_version": schema_version, "min_app_version": min_app_version, "updated_at": datetime.now(UTC)}
    changed = connection.execute(update(_STAMPED).where(_STAMPED.c.id == META_ROW).values(**values)).rowcount
    if not changed:
        connection.execute(insert(_STAMPED).values(id=META_ROW, config_version=0, **values))
