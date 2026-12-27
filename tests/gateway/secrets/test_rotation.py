"""Rotating the master key: every stored credential moves to the new key, or none does, and it can move back."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, make_url, text, update

from tests.gateway import postgres
from tests.gateway.secrets.helpers import SECRET, configured, new_key, open_target, with_key
from tests.gateway.storage.conftest import DATABASE_VARIABLE, Target
from web_router_gateway.cli import main
from web_router_gateway.config import load_config
from web_router_gateway.secrets import SecretsError, bootstrap, unlock
from web_router_gateway.secrets.vault import Vault
from web_router_gateway.storage import open_store
from web_router_gateway.storage.models import vendor_credential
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


def test_a_refusal_names_the_key_settings_that_are_set(target: Target) -> None:
    neither = r"^neither secrets\.master_key nor secrets\.previous_master_key is .* restore that key from its backup$"
    with open_target(target) as store:
        _seed(store, target)
        with pytest.raises(SecretsError, match=neither):
            _unlocked(store, _holding(target, new_key(), new_key()))
        with pytest.raises(SecretsError, match=r"not the one .* as secrets\.previous_master_key\. .* the new one$"):
            _unlocked(store, with_key(target, new_key()))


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


def test_the_command_moves_the_store_and_shows_neither_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "gateway.yaml"
    secrets = "{ master_key: env:GW_TEST_CURRENT, previous_master_key: env:GW_TEST_PREVIOUS }"
    path.write_text(f"data_dir: {tmp_path / 'data'}\nsecrets: {secrets}\n")
    monkeypatch.setenv("GW_TEST_CURRENT", NEW)
    monkeypatch.setenv("GW_TEST_PREVIOUS", OLD)
    config = load_config(path).config

    def assert_rotate_says(expected: str) -> None:
        assert main(["--config", str(path), "rotate-master-key"]) == 0
        shown = capsys.readouterr()
        assert expected in shown.out
        assert not [secret for secret in (OLD, NEW, SECRET) if secret in shown.out + shown.err]

    assert main(["--config", str(path), "migrate"]) == 0
    assert_rotate_says("holds no encrypted credential")
    with open_store(config) as store:
        swapped = {"GW_TEST_CURRENT": OLD, "GW_TEST_PREVIOUS": NEW}
        bootstrap(store.engine, config, swapped).write("exa-main", {"api_key": SECRET})
    assert_rotate_says("moved all 1 stored credentials")
    assert_rotate_says("already uses secrets.master_key")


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


def _run_meanwhile(store: Store, statement: str, work: threading.Thread) -> list[bool]:
    """Start ``work`` just before the store's first ``statement``; the list then says whether it had to wait."""
    waited: list[bool] = []

    def start(*args: Any) -> None:
        if args[2].startswith(statement) and not waited:
            work.start()
            work.join(0.5)
            waited.append(work.is_alive())

    event.listen(store.engine, "before_cursor_execute", start)
    return waited


@pytest.mark.parametrize("target", ["postgres"], indirect=True)  # SQLite has one writer at a time
def test_a_write_during_a_rotation_waits_and_uses_the_new_key(target: Target) -> None:
    with open_target(target) as store:
        _seed(store, target)
        both = _unlocked(store, _holding(target, NEW, OLD))
        writer = threading.Thread(target=both.write, args=("exa-new", {"api_key": SECRET}))
        waited = _run_meanwhile(store, "UPDATE", writer)
        both.rotate()
        writer.join(10)

        assert waited == [True]
        _assert_opens_only_with(store, target, NEW, (*IDS, "exa-new"))


@pytest.mark.parametrize("target", ["postgres"], indirect=True)
def test_a_rotation_moves_a_credential_stored_while_it_waited_at_repeatable_read(target: Target) -> None:
    url = make_url(target.environ[DATABASE_VARIABLE])
    server = postgres.engine(url.render_as_string(hide_password=False))
    with server.begin() as connection:
        level = "default_transaction_isolation = 'repeatable read'"
        connection.execute(text(f'ALTER DATABASE "{url.database}" SET {level}'))
    server.dispose()

    with open_target(target) as store:
        _seed(store, target)
        both = _unlocked(store, _holding(target, NEW, OLD))
        rotation = threading.Thread(target=both.rotate)
        waited = _run_meanwhile(store, "INSERT INTO vendor_credential", rotation)
        both.write("exa-new", {"api_key": SECRET})
        rotation.join(10)

        assert waited == [True]
        _assert_opens_only_with(store, target, NEW, (*IDS, "exa-new"))
