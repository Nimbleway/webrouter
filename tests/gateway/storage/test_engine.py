"""Every SQLite connection runs in WAL mode, or the store refuses to open."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import text

from tests.gateway.storage.conftest import sqlite_target
from web_router_gateway.cli import main
from web_router_gateway.storage import GatewayStoreError, open_store
from web_router_gateway.storage import engine as engine_module
from web_router_gateway.storage.command import EXIT_STORE
from web_router_gateway.storage.engine import sqlite_connect


def test_an_opened_store_runs_in_wal_mode(tmp_path: Path) -> None:
    with open_store(sqlite_target(tmp_path).config, migrate_schema=True) as store, store.engine.connect() as connection:
        assert connection.execute(text("PRAGMA journal_mode")).scalar_one() == "wal"


def test_a_connection_that_refuses_wal_is_refused() -> None:
    connection = sqlite3.connect(":memory:")  # SQLite keeps an in-memory database's journal in memory
    try:
        with pytest.raises(GatewayStoreError, match="refused WAL mode \\(it reports 'memory'\\)"):
            sqlite_connect(connection, None)
    finally:
        connection.close()


@pytest.mark.parametrize(
    "url",
    ["sqlite:///{tmp}/gw.sqlite3?timeout=MARK", "postgresql://gw@127.0.0.1:1/gw?MARK=1"],
    ids=["sqlite-bad-value", "postgres-unknown-option"],
)
def test_a_bad_option_gets_a_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], url: str
) -> None:
    monkeypatch.setenv("WEB_ROUTER_GATEWAY_DATABASE_URL", url.format(tmp=tmp_path))
    assert main(["migrate"]) == EXIT_STORE
    err = capsys.readouterr().err
    assert "option the database driver cannot use" in err
    assert "MARK" not in err


def test_an_unrelated_setup_failure_is_not_called_a_bad_option(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise TypeError("a setup bug")

    monkeypatch.setattr(engine_module, "create_engine", broken)
    with pytest.raises(TypeError, match="a setup bug"):
        open_store(sqlite_target(tmp_path).config, migrate_schema=True)
