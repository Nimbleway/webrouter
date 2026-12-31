"""``up`` counts charges into the daily totals in the background, each once, also after a kill."""

from __future__ import annotations

import contextlib
import signal
import sqlite3
from dataclasses import replace
from pathlib import Path

from tests.gateway.accounting.schema import fresh_store
from tests.gateway.notifications.helpers import wait_for
from tests.gateway.postgres import engine
from tests.gateway.server.conftest import Up, _search
from tests.gateway.server.test_up import STARTUP_SECONDS, _env, _wait_ready
from tests.gateway.server.test_up_recovery import _up
from tests.gateway.server.test_up_stop import OTHERS, WAITING
from tests.gateway.storage.conftest import postgres_database
from tests.gateway.usage.helpers import CALL, DAY, catch_up, charge, on, totals
from web_router_gateway.config import GatewayConfig
from web_router_gateway.storage.url import database_url, sqlite_path

__all__ = ["postgres_database"]


def test_up_counts_the_charges_already_recorded_as_it_starts(serving: Up) -> None:
    env = serving.env
    assert _search(env, serving.token).status_code == 200
    serving.process.send_signal(signal.SIGTERM)
    assert serving.process.wait(timeout=STARTUP_SECONDS) == 0
    with _up(env) as restarted:
        _wait_ready(env, restarted)
        wait_for(lambda: _charges(env) == 1)


def _charges(env: dict[str, str]) -> int | None:
    """Read the file itself: ``up`` owns the database while it runs."""
    database = sqlite_path(database_url(GatewayConfig(data_dir=env["WEB_ROUTER_GATEWAY_DATA_DIR"])))
    with contextlib.closing(sqlite3.connect(database)) as connection:
        return connection.execute("SELECT SUM(charges) FROM usage_daily").fetchone()[0]


def test_a_gateway_killed_halfway_through_a_batch_leaves_it_to_the_next_start(
    postgres_database: str, tmp_path: Path
) -> None:
    env = _env(tmp_path)
    env["WEB_ROUTER_GATEWAY_DATABASE_URL"] = f"{postgres_database}?application_name=up"
    with fresh_store("postgres", engine(postgres_database)) as store:
        db, blocker = store.db, store.connect()
        charge(store, "counted", 100, on(DAY))
        catch_up(store)
        charge(store, "first", 100, on(DAY, replace(CALL, team_id="blue")))
        charge(store, "second", 100, on(DAY))
        before = totals(store)
        blocker.execute(
            "SELECT 1 FROM usage_daily FOR UPDATE"
        )  # the batch has added blue's total when it reaches red's
        with _up(env) as process:
            _wait_ready(env, process)
            wait_for(lambda: process.poll() is not None or len(db.rows(WAITING)) == 1)
            process.kill()
            process.communicate()
        blocker.commit()
        wait_for(lambda: not db.rows(OTHERS))
        assert totals(store) == before
        with _up(env) as restarted:
            _wait_ready(env, restarted)
            wait_for(lambda: totals(store) != before)
        assert totals(store) == [(str(DAY), "blue", 1, 100, 0, 0), (str(DAY), "red", 2, 200, 0, 0)]
