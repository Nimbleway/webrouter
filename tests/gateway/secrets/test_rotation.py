"""Rotating the master key: every stored credential moves to the new key, or none does, and it can move back."""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import delete, event, insert, select, update

from tests.gateway.secrets.helpers import SECRET, configured, new_key, open_target, with_key
from tests.gateway.storage.conftest import Target
from web_router_gateway.secrets import SecretsError, bootstrap, unlock
from web_router_gateway.secrets.vault import Vault
from web_router_gateway.storage.models import master_key_check, vendor_credential
from web_router_gateway.storage.store import Store

OLD, NEW = new_key(), new_key()
IDS = ("exa-main", "tavily-main")


def _holding(target: Target, current: str, previous: str) -> Target:
    secrets = {"master_key": "env:GW_TEST_CURRENT", "previous_master_key": "env:GW_TEST_PREVIOUS"}
    environ = {**target.environ, "GW_TEST_CURRENT": current, "GW_TEST_PREVIOUS": previous}
    return replace(target, config=configured(target, secrets=secrets), environ=environ)


def _unlocked(store: Store, target: Target) -> Vault:
    opened = unlock(store.engine, target.config, target.environ)
    assert opened is not None
    return opened


def _seed(store: Store, target: Target) -> None:
    under_old = with_key(target, OLD)
    for credential_id in IDS:
        bootstrap(store.engine, under_old.config, under_old.environ).write(credential_id, {"api_key": SECRET})


def _assert_opens_only_with(store: Store, target: Target, key: str, ids: tuple[str, ...] = IDS) -> None:
    opened = _unlocked(store, with_key(target, key))
    assert [opened.read(credential_id) for credential_id in ids] == [{"api_key": SECRET}] * len(ids)
    with pytest.raises(SecretsError, match="not the one"):
        _unlocked(store, with_key(target, OLD if key == NEW else NEW))


def test_credentials_open_throughout_a_rotation_and_after_the_way_back(target: Target) -> None:
    with open_target(target) as store:
        _seed(store, target)
        both = _unlocked(store, _holding(target, NEW, OLD))
        both.write("exa-new", {"api_key": SECRET})  # a replica that holds only the old key must open it
        everything = (*IDS, "exa-new")
        _assert_opens_only_with(store, target, OLD, everything)
        assert both.read("exa-main") == {"api_key": SECRET}

        assert both.rotate() == 3
        assert both.read("exa-main") == {"api_key": SECRET}
        _assert_opens_only_with(store, target, NEW, everything)
        assert both.rotate() is None

        assert _unlocked(store, _holding(target, OLD, NEW)).rotate() == 3
        _assert_opens_only_with(store, target, OLD, everything)


def test_an_empty_database_adopts_the_current_key_and_neither_key_matching_is_refused(target: Target) -> None:
    both = _holding(target, NEW, OLD)
    with open_target(target) as store:
        bootstrap(store.engine, both.config, both.environ).write("exa-main", {"api_key": SECRET})
        _assert_opens_only_with(store, target, NEW, ("exa-main",))
        with pytest.raises(SecretsError, match="not the one"):
            _unlocked(store, _holding(target, new_key(), new_key()))


def test_an_interrupted_rotation_changes_nothing_and_runs_again(target: Target) -> None:
    updates: list[str] = []

    def stop_at_the_second_row(*args: Any) -> None:
        if args[2].startswith("UPDATE"):
            updates.append(args[2])
            if len(updates) == 2:
                raise KeyboardInterrupt

    with open_target(target) as store:
        _seed(store, target)
        both = _unlocked(store, _holding(target, NEW, OLD))
        event.listen(store.engine, "before_cursor_execute", stop_at_the_second_row)
        with pytest.raises(KeyboardInterrupt):
            both.rotate()
        _assert_opens_only_with(store, target, OLD)

        assert both.rotate() == 2
        _assert_opens_only_with(store, target, NEW)


def test_a_damaged_credential_is_named_and_nothing_is_rotated(target: Target) -> None:
    with open_target(target) as store:
        _seed(store, target)
        damaged = update(vendor_credential).where(vendor_credential.c.id == "tavily-main").values(wrapped_key=b"0" * 60)
        with store.engine.begin() as connection:
            connection.execute(damaged)
        with pytest.raises(SecretsError, match="credential tavily-main does not decrypt, so nothing was changed"):
            _unlocked(store, _holding(target, NEW, OLD)).rotate()
        _assert_opens_only_with(store, target, OLD, ("exa-main",))


def test_a_backup_from_before_the_rotation_opens_with_both_keys_and_rotates_again(target: Target) -> None:
    tables = (vendor_credential, master_key_check)
    with open_target(target) as store:
        _seed(store, target)
        both = _unlocked(store, _holding(target, NEW, OLD))
        with store.engine.begin() as connection:
            backup = [connection.execute(select(table)).mappings().all() for table in tables]
        both.rotate()
        with store.engine.begin() as connection:
            for table, rows in zip(tables, backup, strict=True):
                connection.execute(delete(table))
                connection.execute(insert(table), [dict(row) for row in rows])

        _assert_opens_only_with(store, target, OLD)
        assert _unlocked(store, _holding(target, NEW, OLD)).rotate() == 2
        _assert_opens_only_with(store, target, NEW)


def test_a_process_left_with_the_old_key_is_told_so_and_writes_nothing(target: Target) -> None:
    with open_target(target) as store:
        _seed(store, target)
        behind = _unlocked(store, with_key(target, OLD))
        _unlocked(store, _holding(target, NEW, OLD)).rotate()

        with pytest.raises(SecretsError, match="not the one"):
            behind.read("exa-main")
        with pytest.raises(SecretsError, match="not the one"):
            behind.write("exa-main", {"api_key": "test-other"})
        _assert_opens_only_with(store, target, NEW)


@pytest.mark.parametrize("target", ["postgres"], indirect=True)  # SQLite has one writer at a time
def test_a_write_during_a_rotation_waits_and_uses_the_new_key(target: Target) -> None:
    waited: list[bool] = []

    with open_target(target) as store:
        _seed(store, target)
        both = _unlocked(store, _holding(target, NEW, OLD))
        writer = threading.Thread(target=both.write, args=("exa-new", {"api_key": SECRET}))

        def write_meanwhile(*args: Any) -> None:
            if args[2].startswith("UPDATE") and not waited:
                writer.start()
                writer.join(0.5)
                waited.append(writer.is_alive())

        event.listen(store.engine, "before_cursor_execute", write_meanwhile)
        both.rotate()
        writer.join(10)

        assert waited == [True]
        _assert_opens_only_with(store, target, NEW, (*IDS, "exa-new"))
