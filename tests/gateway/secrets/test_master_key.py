"""The key file the Gateway creates for SQLite: used as it is, private, and on disk before it is needed."""

from __future__ import annotations

import errno
import os
from pathlib import Path
from stat import S_ISDIR

import pytest
from sqlalchemy import event

from tests.gateway.secrets.helpers import configured, new_key, open_target
from tests.gateway.storage.conftest import Target
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.secrets import bootstrap


def _disk_full(_: int) -> None:
    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


@pytest.mark.parametrize("target", ["sqlite"], indirect=True)
def test_a_key_file_another_run_created_is_used_as_it_is_unless_others_can_read_it(
    target: Target, tmp_path: Path
) -> None:
    (tmp_path / "data").mkdir()
    key_file, key = tmp_path / "data" / "master.key", new_key()
    key_file.write_text(key)
    key_file.chmod(0o640)

    with open_target(target) as store:
        with pytest.raises(GatewayConfigError, match="other users can read"):
            bootstrap(store.engine, target.config)
        key_file.chmod(0o600)
        bootstrap(store.engine, target.config)
        assert key_file.read_text() == key


@pytest.mark.parametrize("target", ["sqlite"], indirect=True)
def test_a_new_key_is_on_disk_before_the_database_depends_on_it(
    target: Target, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps: list[str] = []
    monkeypatch.setattr(os, "fsync", lambda fd: steps.append("folder" if S_ISDIR(os.fstat(fd).st_mode) else "file"))

    with open_target(target) as store:
        event.listen(store.engine, "before_cursor_execute", lambda *args: steps.append(args[2].split()[0]))
        bootstrap(store.engine, target.config)

    assert [step for step in steps if step not in ("BEGIN", "SELECT")] == ["file", "folder", "INSERT"]


@pytest.mark.parametrize("target", ["sqlite"], indirect=True)
def test_a_key_that_fails_to_reach_the_disk_leaves_nothing_behind_and_the_next_run_starts_clean(
    target: Target, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_target(target) as store:
        before = set((tmp_path / "data").iterdir())
        with monkeypatch.context() as patch, pytest.raises(GatewayConfigError, match="No space left"):
            patch.setattr(os, "fsync", _disk_full)
            bootstrap(store.engine, target.config)
        assert set((tmp_path / "data").iterdir()) == before

        bootstrap(store.engine, target.config)
        assert (tmp_path / "data" / "master.key").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("target", ["sqlite"], indirect=True)
def test_a_failed_run_never_removes_or_replaces_a_key_file_that_was_there(
    target: Target, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "data").mkdir()
    key_file, key = tmp_path / "data" / "master.key", new_key()
    key_file.write_text(key)
    key_file.chmod(0o600)

    with open_target(target) as store, pytest.raises(GatewayConfigError, match="No space left"):
        monkeypatch.setattr(os, "fsync", _disk_full)
        bootstrap(store.engine, target.config)

    assert key_file.read_text() == key


@pytest.mark.parametrize("target", ["sqlite"], indirect=True)
def test_a_key_file_that_cannot_be_created_says_why(target: Target, tmp_path: Path) -> None:
    (tmp_path / "taken").write_text("")
    config = configured(target, data_dir=str(tmp_path / "taken" / "data"))

    with open_target(target) as store, pytest.raises(GatewayConfigError, match="cannot create the master key file"):
        bootstrap(store.engine, config)
