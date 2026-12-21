"""One process owns a SQLite store: a second is refused, also while the owner is paused, and after it resumes."""

from __future__ import annotations

import errno
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from sqlalchemy import text

from tests.gateway.storage.conftest import sqlite_target
from web_router_gateway.storage import GatewayStoreError, open_store
from web_router_gateway.storage import owner as owner_module

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="pauses the owner with SIGSTOP")

# The owner: open the store, report, write a row each time the parent asks, exit on "quit".
OWNER = textwrap.dedent(
    """
    import sys
    from sqlalchemy import text
    from web_router_gateway.config import GatewayConfig
    from web_router_gateway.storage import open_store

    store = open_store(GatewayConfig.model_validate({"data_dir": sys.argv[1]}), migrate_schema=True)
    with store.engine.begin() as connection:
        connection.execute(text("CREATE TABLE IF NOT EXISTS beats (n INTEGER)"))
    print("ready", flush=True)
    for line in sys.stdin:
        if line.strip() == "quit":
            break
        with store.engine.begin() as connection:
            connection.execute(text("INSERT INTO beats VALUES (1)"))
        print("wrote", flush=True)
    store.close()
    """
)


def test_a_second_open_in_the_same_process_is_refused(tmp_path: Path) -> None:
    target = sqlite_target(tmp_path)
    with (
        open_store(target.config, migrate_schema=True),
        pytest.raises(GatewayStoreError, match="another webrouter-gateway process owns"),
    ):
        open_store(target.config)
    open_store(target.config).close()  # released on close


def test_a_symlinked_path_is_the_same_owner(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "alias").symlink_to(tmp_path / "real")
    with (
        open_store(sqlite_target(tmp_path / "real").config, migrate_schema=True),
        pytest.raises(GatewayStoreError, match="owns"),
    ):
        open_store(sqlite_target(tmp_path / "alias").config)


@posix_only
def test_a_paused_owner_keeps_the_store_and_resumes_writing(tmp_path: Path) -> None:
    owner = subprocess.Popen(
        [sys.executable, "-c", OWNER, str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert owner.stdin is not None and owner.stdout is not None
    try:
        assert owner.stdout.readline().strip() == "ready"
        target = sqlite_target(tmp_path)
        with pytest.raises(GatewayStoreError, match="owns"):
            open_store(target.config)

        os.kill(owner.pid, signal.SIGSTOP)
        with pytest.raises(GatewayStoreError, match="owns"):
            open_store(target.config)
        os.kill(owner.pid, signal.SIGCONT)

        owner.stdin.write("beat\n")
        owner.stdin.flush()
        assert owner.stdout.readline().strip() == "wrote"
        owner.stdin.write("quit\n")
        owner.stdin.flush()
        assert owner.wait(timeout=30) == 0
    finally:
        if owner.poll() is None:
            os.kill(owner.pid, signal.SIGCONT)
            owner.kill()
    with open_store(sqlite_target(tmp_path).config) as store, store.engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM beats")).scalar_one() == 1


def test_a_file_system_without_locks_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_locks(_handle: object) -> None:
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(owner_module, "lock_file", no_locks)
    with pytest.raises(GatewayStoreError, match=r"cannot lock .*No locks available.*local file system"):
        open_store(sqlite_target(tmp_path).config, migrate_schema=True)
    assert not (tmp_path / "gateway.sqlite3").exists()


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs POSIX permissions that bind")
def test_an_unwritable_data_folder_is_refused_with_its_path(tmp_path: Path) -> None:
    tmp_path.chmod(0o500)
    try:
        with pytest.raises(GatewayStoreError, match=r"cannot own the SQLite database in .*data: Permission denied"):
            open_store(sqlite_target(tmp_path / "data").config, migrate_schema=True)
    finally:
        tmp_path.chmod(0o700)


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_a_planted_lock_symlink_is_refused_and_its_target_untouched(tmp_path: Path) -> None:
    target = tmp_path / "precious.txt"
    target.write_text("keep me\n", encoding="utf-8")
    (tmp_path / "gateway.sqlite3.lock").symlink_to(target)
    with pytest.raises(GatewayStoreError, match="cannot own the SQLite database"):
        open_store(sqlite_target(tmp_path).config, migrate_schema=True)
    assert target.read_text(encoding="utf-8") == "keep me\n"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_a_repointed_database_symlink_cannot_swap_the_owned_file(tmp_path: Path) -> None:
    link = tmp_path / "gateway.sqlite3"
    link.symlink_to(tmp_path / "a.sqlite3")
    with open_store(sqlite_target(tmp_path).config, migrate_schema=True) as store:
        link.unlink()
        link.symlink_to(tmp_path / "b.sqlite3")
        store.engine.dispose()  # the next connection is a new one, opened after the repoint
        with store.engine.connect() as connection:
            opened = connection.execute(text("PRAGMA database_list")).one()[2]
    assert Path(opened) == (tmp_path / "a.sqlite3").resolve()
    assert not (tmp_path / "b.sqlite3").exists()
