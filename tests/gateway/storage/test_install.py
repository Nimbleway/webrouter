"""Installing on an empty store, repeating it, and retrying after a failed or concurrent attempt."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

import pytest
from sqlalchemy import Engine, event, inspect

from tests.gateway.storage.conftest import DATABASE_VARIABLE as DATABASE
from tests.gateway.storage.conftest import Target
from web_router_gateway.storage import SCHEMA_VERSION, GatewayStoreError, open_store
from web_router_gateway.storage.compat import SchemaState


def _tables(target: Target) -> set[str]:
    with open_store(target.config, environ=target.environ) as store:
        return set(inspect(store.engine).get_table_names())


def test_an_empty_store_installs_and_records_its_versions(target: Target) -> None:
    with open_store(target.config, migrate_schema=True, environ=target.environ) as store:
        assert store.before is None
        assert store.migrated
        assert store.state == SchemaState(SCHEMA_VERSION, "0.1.0.dev0", 0)
    assert {"meta", "alembic_version"} <= _tables(target)


def test_installing_again_changes_nothing(target: Target) -> None:
    open_store(target.config, migrate_schema=True, environ=target.environ).close()
    with open_store(target.config, migrate_schema=True, environ=target.environ) as store:
        assert not store.migrated
        assert store.state.schema_version == SCHEMA_VERSION


def test_a_failed_install_leaves_nothing_and_the_retry_succeeds(target: Target) -> None:
    def crash(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        if statement.lstrip().upper().startswith("INSERT INTO META"):
            raise RuntimeError("killed after creating the table, before the stamp")

    event.listen(Engine, "before_cursor_execute", crash)
    try:
        with pytest.raises(RuntimeError, match="killed"):
            open_store(target.config, migrate_schema=True, environ=target.environ)
    finally:
        event.remove(Engine, "before_cursor_execute", crash)

    with pytest.raises(GatewayStoreError, match="no Gateway schema"):
        open_store(target.config, environ=target.environ)
    with open_store(target.config, migrate_schema=True, environ=target.environ) as store:
        assert store.state.schema_version == SCHEMA_VERSION


def test_concurrent_postgres_installs_take_turns(postgres_database: str) -> None:
    """Four ``migrate`` processes at once, as two init containers and a retried Job would run."""
    env = {**os.environ, DATABASE: postgres_database}
    config = {"database": {"url": f"env:{DATABASE}"}}
    command = [sys.executable, "-m", "web_router_gateway", "migrate"]
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as handle:
        handle.write(json.dumps(config))
    try:
        runs = [
            subprocess.Popen(
                [*command[:3], "--config", handle.name, command[3]],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(4)
        ]
        outcomes = [(*run.communicate(timeout=60), run.returncode) for run in runs]
    finally:
        os.unlink(handle.name)
    assert [code for _, _, code in outcomes] == [0] * 4, outcomes
    assert sum("migrated" in out for out, _, _ in outcomes) == 1
