"""A binary refuses a schema it cannot serve, and says which command or upgrade fixes it."""

from __future__ import annotations

import pytest
from sqlalchemy import delete, text, update

from tests.gateway.storage.conftest import Target
from web_router_gateway.storage import MIN_SCHEMA_VERSION, SCHEMA_VERSION, GatewayStoreError, open_store
from web_router_gateway.storage.compat import SchemaState, check
from web_router_gateway.storage.models import meta


def _set_meta(target: Target, **values: object) -> None:
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    with store, store.engine.begin() as connection:
        connection.execute(update(meta).values(**values))


def test_an_empty_store_is_refused_until_migrated(target: Target) -> None:
    with pytest.raises(GatewayStoreError, match=r"no Gateway schema yet: run `webrouter-gateway migrate`"):
        open_store(target.config, environ=target.environ)


def test_an_older_schema_is_refused_with_the_migrate_command(target: Target) -> None:
    _set_meta(target, schema_version=MIN_SCHEMA_VERSION - 1)
    with pytest.raises(GatewayStoreError, match=r"back up the database, then run `webrouter-gateway migrate`"):
        open_store(target.config, environ=target.environ)


def test_a_schema_for_a_newer_binary_is_refused_with_the_upgrade(target: Target) -> None:
    _set_meta(target, min_app_version="99.0.0")
    with pytest.raises(GatewayStoreError, match=r"migrated for webrouter-gateway 99\.0\.0 or later.*upgrade"):
        open_store(target.config, environ=target.environ)


def test_a_newer_additive_schema_still_serves_the_previous_binary(target: Target) -> None:
    _set_meta(target, schema_version=SCHEMA_VERSION + 1)
    with open_store(target.config, environ=target.environ) as store:
        assert store.state.schema_version == SCHEMA_VERSION + 1


def test_migrate_leaves_a_schema_from_a_newer_release_alone(target: Target) -> None:
    _set_meta(target, schema_version=SCHEMA_VERSION + 1)
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    with store, store.engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num = '9999'"))
    with open_store(target.config, migrate_schema=True, environ=target.environ) as store:
        assert (store.migrated, store.state.schema_version) == (False, SCHEMA_VERSION + 1)


def test_a_meta_table_without_its_row_is_refused(target: Target) -> None:
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    with store, store.engine.begin() as connection:
        connection.execute(delete(meta))
    with pytest.raises(GatewayStoreError, match="restore it from a backup"):
        open_store(target.config, migrate_schema=True, environ=target.environ)


@pytest.mark.parametrize(
    ("state", "app", "message"),
    [
        (SchemaState(MIN_SCHEMA_VERSION, "0.1.0", 0), "0.1.0", None),
        (SchemaState(MIN_SCHEMA_VERSION, "0.1.0", 0), "0.2.0", None),
        (SchemaState(MIN_SCHEMA_VERSION, "0.2.0", 0), "0.1.5", "upgrade webrouter-gateway"),
        (SchemaState(MIN_SCHEMA_VERSION, "0.1.0", 0), "0.1.0.dev0", "upgrade webrouter-gateway"),
        (SchemaState(MIN_SCHEMA_VERSION, "not a version", 0), "0.1.0", "restore it from a backup"),
    ],
)
def test_version_rules(state: SchemaState, app: str, message: str | None) -> None:
    if message is None:
        assert check(state, app) is state
    else:
        with pytest.raises(GatewayStoreError, match=message):
            check(state, app)
