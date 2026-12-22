"""Run the Gateway's Alembic revisions on an engine, from code: no alembic.ini, no ``alembic`` command."""

from __future__ import annotations

import threading

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, text

from web_router_gateway.storage.compat import SchemaState, read_state

SCRIPT_LOCATION = "web_router_gateway:migrations"
# Alembic keeps its running context in a module global, so one process runs one migration at a time.
_ALEMBIC = threading.Lock()
# Any fixed 64-bit number works; this one spells "webroute" in ASCII.
MIGRATION_LOCK = 0x776562726F757465


def alembic_config(connection: Connection | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", SCRIPT_LOCATION)
    config.attributes["connection"] = connection
    return config


def script_directory() -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config())


def upgrade(engine: Engine) -> tuple[SchemaState | None, SchemaState | None]:
    """Bring the database to the head revision; return its state before and after.

    Everything runs in one transaction, so a failure leaves the database as it was and the next
    attempt starts over. SQLite's ``BEGIN IMMEDIATE`` and its single owner keep other writers out; on
    PostgreSQL a transaction-scoped advisory lock comes first, so concurrent ``migrate`` runs (two init
    containers, a retried Job) take turns and the later ones find nothing left to do. A database a
    newer release migrated is left as it is: :func:`compat.check` decides whether this binary serves it.
    """
    with _ALEMBIC, engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK})
        before = read_state(connection)
        current = MigrationContext.configure(connection).get_current_revision()
        if current is None or current in {script.revision for script in script_directory().walk_revisions()}:
            command.upgrade(alembic_config(connection), "head")
        after = read_state(connection)
    return before, after
