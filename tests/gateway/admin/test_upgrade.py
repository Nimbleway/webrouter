"""A store migrated by an earlier release upgrades to this one with its keys and recorded spend intact."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, select, text, update
from sqlalchemy.exc import DBAPIError
from tests.gateway.accounting.db import Store
from tests.gateway.storage.conftest import Target
from tests.gateway.usage.helpers import DAY, catch_up, on, totals

from web_router_gateway.admin import budgets, operations
from web_router_gateway.admin.keys import find_key
from web_router_gateway.auth import KeyCache, Plane, records
from web_router_gateway.budgets import key_windows, recover_orphans, reserve, settle
from web_router_gateway.server import dormant
from web_router_gateway.storage import SCHEMA_VERSION, migrate
from web_router_gateway.storage.compat import check, read_state
from web_router_gateway.storage.engine import create_store_engine
from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.models import budget_windows, key_budgets, metadata, virtual_key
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


@pytest.mark.parametrize("revision", ["0006", "0007", "0008", "0009"])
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


def test_a_key_older_than_the_unused_days_starts_them_at_the_upgrade(bare: Engine) -> None:
    _migrate_to(bare, "0011")
    kid = records.create_virtual_key(bare, team="default", alias="ci").kid
    upgraded = datetime.now(UTC)
    with bare.begin() as connection:
        connection.execute(update(virtual_key).values(created_at=upgraded - timedelta(days=400)))
    migrate.upgrade(bare)
    dormant.check_keys(bare, KeyCache(bare), upgraded + timedelta(days=83) - timedelta(seconds=1))
    with bare.connect() as connection:
        assert connection.execute(select(virtual_key.c.idle_warned_at)).all() == [(None,)]
    assert find_key(bare, "ci").kid == kid


def test_the_previous_schema_is_refused(bare: Engine) -> None:
    _migrate_to(bare, "0009")
    with bare.connect() as connection, pytest.raises(GatewayStoreError, match="schema is version 9"):
        check(read_state(connection))


@pytest.mark.parametrize("revision", ["0008", "0009"])
def test_a_store_in_use_upgrades_with_its_spend_holds_and_usage(bare: Engine, target: Target, revision: str) -> None:
    _migrate_to(bare, revision)
    kid = records.create_virtual_key(bare, team="red", alias="ci").kid
    row = {"kid": kid, "period": "day", "limit_micros": 5000, "hard": True, "updated_at": datetime.now(UTC)}
    with bare.begin() as connection:
        connection.execute(key_budgets.insert().values(**row))
    _open_before(bare, budgets.budget_id(kid, "day"), start=f"{DAY}T00:00:00+00:00")
    _open_before(bare, "team:red:day", start=str(DAY))  # as paid calls stored it
    store = Store("postgres" if target.dialect == "postgres" else "sqlite", bare)
    ledger = store.db.connection
    for call, micros in (("settled", 700), ("running", 400), ("abandoned", 300)):
        reserve(ledger, call, [1, 2], micros, expires_at=0 if call == "abandoned" else 2**40)
    assert settle(ledger, "settled", 700, sink=on(DAY))
    counted = catch_up(store) if revision == "0009" else 0

    migrate.upgrade(bare)
    noon = datetime(DAY.year, DAY.month, DAY.day, 12, tzinfo=UTC)
    assert key_windows.open_windows(ledger, kid, now=noon) == [1]
    assert settle(ledger, "running", 350, sink=on(DAY))
    assert recover_orphans(ledger, 10**6, sink=on(DAY)) == ["abandoned"]
    assert store.db.rows("SELECT spent_micros, reserved_micros FROM budget_windows") == [(1350, 0)] * 2
    assert counted + catch_up(store) == 3
    assert totals(store) == [(str(DAY), "red", 3, 1050, 1, 300)]
    store.close()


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
        assert set(connection.execute(select(virtual_key.c.kid)).scalars()) == set(kids)


def test_a_key_budget_survives_the_lifetime_upgrade_with_its_checks(bare: Engine) -> None:
    _migrate_to(bare, "0009")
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
        ("key:abc:week", "2099-12-14T00:00:00+09:00", "2099-12-20T15:00Z"),
        ("team:ml:month", "2096-02-01T00:00:00-05:00", "2096-03-01T05:00Z"),
        ("key:abc", "2099-12-17T00:00:00+00:00", "2099-12-18T00:00Z"),  # no period in the id: a day
        ("team:ml:day", "2099-12-17", "2099-12-17T10:00Z"),  # no zone in the start: the earliest end
    ],
)
def test_the_upgrade_gives_a_window_already_open_its_end(bare: Engine, budget: str, start: str, end: str) -> None:
    _migrate_to(bare, "0009")
    _open_before(bare, budget, start=start)
    migrate.upgrade(bare)
    with bare.connect() as connection:
        ends_at = connection.execute(select(budget_windows.c.ends_at)).scalar_one()
    assert ends_at == datetime.fromisoformat(end).timestamp()


def test_only_a_lifetime_window_has_no_end_after_the_upgrade(bare: Engine) -> None:
    _migrate_to(bare, "0009")
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    for budget, days in (("key:old:day", 400), ("key:ended:day", 3), ("key:running:month", 26)):
        _open_before(bare, budget, start=(today - timedelta(days=days)).isoformat())
    migrate.upgrade(bare)
    _open_before(bare, "key:late:day", start=today.isoformat())  # by an older Gateway that still runs
    with bare.connect() as connection:
        ends = dict(connection.execute(select(budget_windows.c.budget_id, budget_windows.c.ends_at)).tuples().all())
    assert ends.pop("key:running:month") > datetime.now(UTC).timestamp()
    assert ends == {"key:old:day": 0, "key:ended:day": 0, "key:late:day": 0}


def test_a_downgrade_drops_lifetime_budgets_and_keeps_the_spend_of_the_running_period(bare: Engine) -> None:
    migrate.upgrade(bare)
    kid = records.create_virtual_key(bare, team="default", alias="ci").kid
    budgets.set_budget(bare, kid, "month", 5000)
    budgets.set_budget(bare, kid, "lifetime", 5000)
    with bare.connect() as connection:
        reserve(connection, "call", key_windows.open_windows(connection, kid), 700, expires_at=2**40)
        assert settle(connection, "call", 700)
    with bare.begin() as connection:
        command.downgrade(migrate.alembic_config(connection), "0009")
    with bare.connect() as connection:
        state = read_state(connection)
        assert state is not None and state.schema_version == 9
        assert connection.execute(select(key_budgets.c.period)).scalars().all() == ["month"]
        assert connection.execute(select(budget_windows.c.spent_micros)).scalars().all() == [700, 700]


def test_a_zone_change_after_the_upgrade_waits_for_a_window_opened_before_it(bare: Engine) -> None:
    _migrate_to(bare, "0009")
    kid = records.create_virtual_key(bare, team="default", alias="ci").kid
    _open_before(bare, budgets.budget_id(kid, "day"), start="2099-12-17T00:00:00+00:00")
    migrate.upgrade(bare)
    budgets.set_budget(bare, kid, "day", 5)
    operations.set_timezone(bare, "Asia/Tokyo", None)
    boundary = datetime(2099, 12, 18, tzinfo=UTC)
    with bare.connect() as connection:
        before = key_windows.open_windows(connection, kid, now=boundary - timedelta(seconds=1))
        after = key_windows.open_windows(connection, kid, now=boundary)
    assert before == [1] and after != before


def _open_before(engine: Engine, *budgets: str, start: str) -> None:
    """One window per budget, as the schema before this one stored them."""
    insert = (
        "INSERT INTO budget_windows (budget_id, period_start, limit_micros, hard) VALUES (:budget, :start, 5000, :hard)"
    )
    with engine.begin() as connection:
        connection.execute(text(insert), [{"budget": one, "start": start, "hard": True} for one in budgets])
