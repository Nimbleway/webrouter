"""A store migrated by an earlier release upgrades to this one with its keys and recorded spend intact."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, select
from tests.gateway.accounting.db import Store
from tests.gateway.storage.conftest import Target
from tests.gateway.usage.helpers import DAY, catch_up, charge, on, recover, totals

from web_router_gateway.admin.keys import find_key
from web_router_gateway.auth import Plane, records
from web_router_gateway.storage import SCHEMA_VERSION, migrate
from web_router_gateway.storage.compat import check, read_state
from web_router_gateway.storage.engine import create_store_engine
from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.models import metadata, team, virtual_key
from web_router_gateway.storage.url import database_url, is_sqlite, sqlite_path


@pytest.fixture
def bare(target: Target) -> Iterator[Engine]:
    """An engine on the target's empty database, with no revision run yet."""
    url = database_url(target.config, target.environ)
    if is_sqlite(url):
        sqlite_path(url).parent.mkdir(parents=True, exist_ok=True)
    engine = create_store_engine(url)
    yield engine
    engine.dispose()


def _migrate_to(engine: Engine, revision: str) -> None:
    with engine.begin() as connection:
        command.upgrade(migrate.alembic_config(connection), revision)


@pytest.mark.parametrize("revision", ["0006", "0007", "0008", "0010", "0013"])
def test_an_earlier_schema_upgrades_with_its_keys(bare: Engine, revision: str) -> None:
    _migrate_to(bare, revision)
    data = records.create_virtual_key(bare, team="default", alias="ci")
    admin = records.create_admin_key(bare, actor="ops")
    migrate.upgrade(bare)
    with bare.connect() as connection:
        state = read_state(connection)
        assert state is not None and state.schema_version == SCHEMA_VERSION
        assert compare_metadata(MigrationContext.configure(connection), metadata) == []
        assert records.load(connection, Plane.DATA, data.kid) is not None
        assert records.load(connection, Plane.ADMIN, admin.kid) is not None
    assert find_key(bare, "ci").kid == data.kid


@pytest.mark.parametrize("revision", ["0006", "0009"])
def test_an_earlier_schema_gives_each_team_its_keys_name_a_row(bare: Engine, revision: str) -> None:
    _migrate_to(bare, revision)
    named = [("a", "ci"), ("a", "deploy"), ("b", "ci")]
    kids = [records.create_virtual_key(bare, team=name, alias=alias).kid for name, alias in named]
    migrate.upgrade(bare)
    with bare.connect() as connection:
        rows = connection.execute(select(team.c.id, team.c.deleted_at).order_by(team.c.id)).all()
    assert [tuple(row) for row in rows] == [("a", None), ("b", None), ("default", None)]
    assert [find_key(bare, alias, name).kid for name, alias in named] == kids


def test_the_schema_before_this_release_is_refused(bare: Engine) -> None:
    _migrate_to(bare, "0013")
    with bare.connect() as connection, pytest.raises(GatewayStoreError, match="schema is version 13"):
        check(read_state(connection))


def test_spend_recorded_before_the_upgrade_counts_as_usage(bare: Engine, target: Target) -> None:
    """Written by this release's code, then taken back to the older schema, which drops what it did not have."""
    migrate.upgrade(bare)
    earlier = Store("postgres" if target.dialect == "postgres" else "sqlite", bare)
    charge(earlier, "settled", 700, on(DAY))
    recover(earlier, "orphan", on(DAY))
    earlier.close()
    with bare.begin() as connection:
        command.downgrade(migrate.alembic_config(connection), "0008")
    migrate.upgrade(bare)
    upgraded = Store(earlier.dialect, bare)
    assert catch_up(upgraded) == 2
    assert totals(upgraded) == [(str(DAY), "red", 2, 700, 1, 10_000)]
    upgraded.close()


def test_repeated_names_stop_the_upgrade_and_name_each_one(bare: Engine) -> None:
    _migrate_to(bare, "0006")
    seeded: list[tuple[str, str | None]] = [
        ("default", "ci"),
        ("default", "ci"),
        ("default", "ops"),
        ("default", "ops"),
        ("ml", "ci"),
        ("ml", "ci"),
    ]
    seeded += [("default", "solo"), ("ml", None), ("ml", None)]
    kids = [records.create_virtual_key(bare, team=team, alias=alias).kid for team, alias in seeded]
    with pytest.raises(GatewayStoreError) as refused:
        migrate.upgrade(bare)
    assert "team 'default': 'ci', 'ops'; team 'ml': 'ci'" in str(refused.value)
    assert "solo" not in str(refused.value) and "None" not in str(refused.value)
    with bare.connect() as connection:
        state = read_state(connection)
        assert state is not None and state.schema_version == 6
        # The kid alone: the full row would name columns later revisions add.
        assert sorted(connection.execute(select(virtual_key.c.kid)).scalars()) == sorted(kids)
