"""The revision chain: one head, one straight line, numbered files, and models that match the migrations."""

from __future__ import annotations

import ast
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import select

from tests.gateway.storage.conftest import Target
from web_router_gateway.admin import keys
from web_router_gateway.admin.budgets import set_budget
from web_router_gateway.auth import records
from web_router_gateway.storage import SCHEMA_VERSION, open_store
from web_router_gateway.storage.compat import read_state
from web_router_gateway.storage.migrate import alembic_config, script_directory
from web_router_gateway.storage.models import key_budgets, metadata


def _revisions() -> list[tuple[str, str | None, Path]]:
    """(revision, down_revision, file) from base to head."""
    script = script_directory()
    walk = reversed(list(script.walk_revisions()))
    return [(rev.revision, rev.down_revision, Path(rev.path)) for rev in walk]


def test_there_is_exactly_one_head() -> None:
    heads = script_directory().get_heads()
    assert len(heads) == 1, f"several Alembic heads {heads}: rebase your revision onto the latest head"


def test_the_chain_is_one_straight_numbered_line() -> None:
    previous: str | None = None
    for number, (revision, down, path) in enumerate(_revisions(), start=1):
        assert revision == f"{number:04d}", f"{path.name}: revisions are numbered 0001, 0002, ... in order"
        assert down == previous, f"{path.name}: down_revision must be the revision before it"
        assert path.name.startswith(f"v{revision}_"), f"{path.name}: name the file v{revision}_<what>.py"
        previous = revision


def test_schema_version_is_the_head_revision() -> None:
    head, _, path = _revisions()[-1]
    stamped = _module_constant(path, "SCHEMA_VERSION")
    assert stamped == int(head) == SCHEMA_VERSION, "set SCHEMA_VERSION in storage/compat.py to the head's number"


def test_every_revision_stamps_its_own_number() -> None:
    for revision, _, path in _revisions():
        assert _module_constant(path, "SCHEMA_VERSION") == int(revision), path.name
        assert "stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)" in path.read_text(encoding="utf-8")


def test_each_downgrade_stamps_the_revision_before_it(target: Target) -> None:
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    with store:
        with store.engine.begin() as connection:
            command.downgrade(alembic_config(connection), _revisions()[0][0])
        for revision, down, _ in _revisions()[1:]:
            with store.engine.begin() as connection:
                command.upgrade(alembic_config(connection), revision)
                command.downgrade(alembic_config(connection), str(down))
                state = read_state(connection)
                assert state is not None and state.schema_version == int(str(down)), revision
                command.upgrade(alembic_config(connection), revision)


def test_the_models_match_the_migrated_schema(target: Target) -> None:
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    with store, store.engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), metadata)
    assert differences == []


def _module_constant(path: Path, name: str) -> object:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{path.name} does not set {name}")


def test_a_key_made_before_service_accounts_has_none_after_the_upgrade(target: Target) -> None:
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    with store:
        with store.engine.begin() as connection:
            command.downgrade(alembic_config(connection), "0012")
        kid = records.create_virtual_key(store.engine, team="default", alias="ci").kid
        with store.engine.begin() as connection:
            command.upgrade(alembic_config(connection), "head")
        found = keys.find_key(store.engine, "ci", "default")
        assert (found.kid, found.service_account, found.enabled) == (kid, None, True)


def test_a_downgrade_that_drops_a_key_column_keeps_the_keys_budgets(target: Target) -> None:
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    with store:
        kid = records.create_virtual_key(store.engine, team="default", alias="ci").kid
        set_budget(store.engine, kid, "day", 1000)
        with store.engine.begin() as connection:
            command.downgrade(alembic_config(connection), "0012")
        with store.engine.begin() as connection:
            assert connection.execute(select(key_budgets.c.kid)).scalars().all() == [kid]


def test_going_back_to_an_older_schema_turns_off_the_keys_members_made(target: Target) -> None:
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    with store:
        records.create_virtual_key(store.engine, team="default", alias="laptop", issued_by="ana")
        records.create_virtual_key(store.engine, team="default", alias="ci")
        with store.engine.begin() as connection:
            command.downgrade(alembic_config(connection), "0014")
        with store.engine.begin() as connection:
            command.upgrade(alembic_config(connection), "head")
        assert keys.find_key(store.engine, "laptop", "default").enabled is False
        assert keys.find_key(store.engine, "ci", "default").enabled is True
