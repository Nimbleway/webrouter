"""A store migrated by an earlier release upgrades to this one with its keys intact and usable."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError
from tests.gateway.storage.conftest import Target

from web_router_gateway.admin import budgets, operations
from web_router_gateway.admin.keys import find_key
from web_router_gateway.auth import Plane, records
from web_router_gateway.budgets import key_windows
from web_router_gateway.storage import SCHEMA_VERSION, migrate
from web_router_gateway.storage.compat import read_state
from web_router_gateway.storage.engine import create_store_engine
from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.models import budget_windows, key_budgets, metadata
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


def test_an_earlier_schema_upgrades_with_its_keys(bare: Engine) -> None:
    _migrate_to(bare, "0006")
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
        assert all(records.load(connection, Plane.DATA, kid) is not None for kid in kids)


def test_a_key_budget_survives_the_lifetime_upgrade_with_its_checks(bare: Engine) -> None:
    _migrate_to(bare, "0007")
    kid = records.create_virtual_key(bare, team="default", alias="ci").kid
    row = {"kid": kid, "limit_micros": 5, "hard": True, "updated_at": datetime.now(UTC)}
    with bare.begin() as connection:
        connection.execute(key_budgets.insert().values(period="day", **row))
    migrate.upgrade(bare)
    with bare.begin() as connection:
        connection.execute(key_budgets.insert().values(period="lifetime", **row))
        assert connection.execute(select(key_budgets.c.period)).scalars().all() == ["day", "lifetime"]
    for bad in ({"period": "year"}, {"period": "week", "limit_micros": 0}):
        with pytest.raises(DBAPIError), bare.begin() as connection:
            connection.execute(key_budgets.insert().values({**row, **bad}))


@pytest.mark.parametrize(
    ("budget", "start", "end"),
    [
        ("key:abc:day", "2026-12-17T00:00:00+00:00", "2026-12-18T00:00Z"),
        ("key:abc:week", "2026-12-14T00:00:00+09:00", "2026-12-20T15:00Z"),
        ("team:ml:month", "2028-02-01T00:00:00-05:00", "2028-03-01T05:00Z"),
        ("key:abc", "2026-12-17T00:00:00+00:00", "2026-12-18T00:00Z"),  # no period in the id: a day
        ("team:ml:day", "2026-12-17", "2026-12-17T10:00Z"),  # no zone in the start: the earliest end
    ],
)
def test_the_upgrade_gives_a_window_already_open_its_end(bare: Engine, budget: str, start: str, end: str) -> None:
    _migrate_to(bare, "0007")
    _open_before(bare, budget, start=start)
    migrate.upgrade(bare)
    with bare.connect() as connection:
        ends_at = connection.execute(select(budget_windows.c.ends_at)).scalar_one()
    assert ends_at == datetime.fromisoformat(end).timestamp()


def test_the_upgrade_gives_every_window_of_a_long_history_its_end(bare: Engine) -> None:
    _migrate_to(bare, "0007")
    _open_before(bare, *(f"key:{n}" for n in range(1001)), start="2026-12-17")  # more than one batch
    migrate.upgrade(bare)
    with bare.connect() as connection:
        assert connection.execute(select(budget_windows.c.id).where(budget_windows.c.ends_at.is_(None))).all() == []


def test_a_zone_change_after_the_upgrade_waits_for_a_window_opened_before_it(bare: Engine) -> None:
    _migrate_to(bare, "0007")
    kid = records.create_virtual_key(bare, team="default", alias="ci").kid
    _open_before(bare, budgets.budget_id(kid, "day"), start="2026-12-17T00:00:00+00:00")
    migrate.upgrade(bare)
    budgets.set_budget(bare, kid, "day", 5)
    operations.set_timezone(bare, "Asia/Tokyo", None)
    boundary = datetime(2026, 12, 18, tzinfo=UTC)
    with bare.connect() as connection:
        before = key_windows.open_windows(connection, kid, now=boundary - timedelta(seconds=1))
        after = key_windows.open_windows(connection, kid, now=boundary)
    assert before == [1] and after != before


def _open_before(engine: Engine, *budgets: str, start: str) -> None:
    """One window per budget, as the schema before this one stored them."""
    insert = (
        "INSERT INTO budget_windows (budget_id, period_start, limit_micros, hard) VALUES (:budget, :start, 5, :hard)"
    )
    with engine.begin() as connection:
        connection.execute(text(insert), [{"budget": one, "start": start, "hard": True} for one in budgets])
