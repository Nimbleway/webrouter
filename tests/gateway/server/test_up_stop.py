"""``up`` stops while its background jobs wait on locked rows, and leaves nothing half-written."""

from __future__ import annotations

import signal
from pathlib import Path

from tests.gateway.accounting.admission import reserve
from tests.gateway.accounting.db import Db
from tests.gateway.accounting.schema import ensure_window, fresh_store
from tests.gateway.notifications.helpers import BUDGET, LIMIT, raise_alerts, states, wait_for
from tests.gateway.postgres import engine
from tests.gateway.server.fake_up import STOP_VARIABLE
from tests.gateway.server.test_up import STARTUP_SECONDS, _env
from tests.gateway.server.test_up_recovery import _up
from tests.gateway.storage.conftest import postgres_database
from web_router_gateway.periodic import MSG_GAVE_UP

__all__ = ["postgres_database"]

WAITING = "SELECT 1 FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
OTHERS = "SELECT 1 FROM pg_stat_activity WHERE datname = current_database() AND application_name = 'up'"
CONFIG = """\
notifications:
  percents: [50, 80]
  destinations: [{ id: ops, kind: webhook, url: env:ALERTS_URL }]
"""


def _ledger(db: Db) -> list[tuple[object, ...]]:
    return db.rows("SELECT state, assumed, spent_micros, reserved_micros FROM budget_reservations, budget_windows")


def test_a_stop_gives_up_on_jobs_waiting_on_locked_rows(postgres_database: str, tmp_path: Path) -> None:
    path = tmp_path / "gateway.yaml"
    path.write_text(CONFIG, encoding="utf-8")
    env = _env(tmp_path, WEB_ROUTER_GATEWAY_CONFIG=str(path), ALERTS_URL="http://127.0.0.1:1/", **{STOP_VARIABLE: "1"})
    env["WEB_ROUTER_GATEWAY_DATABASE_URL"] = f"{postgres_database}?application_name=up"
    with fresh_store("postgres", engine(postgres_database)) as store:
        db, blocker = store.db, store.connect()
        window = ensure_window(db, BUDGET, "2026-12-01", LIMIT)
        reserve(db, "orphan", [window], 1000, lease_until=1)
        db.execute("UPDATE budget_windows SET spent_micros = ?", (LIMIT // 2,))
        db.commit()
        raise_alerts(store.engine, (50, 80), ["ops"])
        db.execute("UPDATE budget_windows SET spent_micros = ?", (LIMIT * 8 // 10,))
        db.commit()
        before = _ledger(db)
        # Recovery has marked the hold when it reaches the window; the round has added the 80% when it reaches the 50%.
        blocker.execute("SELECT 1 FROM budget_windows FOR NO KEY UPDATE")
        blocker.execute("SELECT 1 FROM budget_alerts FOR UPDATE")
        with _up(env) as process:
            wait_for(lambda: process.poll() is not None or len(db.rows(WAITING)) == 2)
            process.send_signal(signal.SIGTERM)
            _, errors = process.communicate(timeout=STARTUP_SECONDS)
        blocker.commit()
        wait_for(lambda: not db.rows(OTHERS))
        assert process.returncode == 0
        assert (_ledger(db), states(db)) == (before, [(50, "ops", "pending")])
    for job in ("recover abandoned budget holds", "send budget alerts"):
        assert MSG_GAVE_UP % job in errors
