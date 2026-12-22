"""A process killed around the settlement commit: the bill is posted once, with every event recoverable.

A child process settles a hold through the event store and dies by SIGKILL, before or after its
commit. The parent then reads the ledger: killed after the commit, there is one charge and every
event row and its outbox entry are there, and a retried settlement writes nothing. Killed before,
there is nothing, and the retry posts the bill once.
"""

from __future__ import annotations

import signal
import subprocess
import sys
from pathlib import Path

import pytest

from tests.gateway.accounting.audit import audit, window
from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.events.crash_child import SETTLED_MICROS
from tests.gateway.events.helpers import CALL, counts
from web_router_gateway import budgets
from web_router_gateway.storage.events import pending, sink_for

ROOT = Path(__file__).resolve().parents[3]
HOLD = 10_000
WRITTEN = {"spend_events": 1, "attempt_events": 2, "access_events": 2, "event_outbox": 1}


def _settle_and_die(store: Store, when: str) -> None:
    url = store.engine.url
    target = str(url.database) if store.dialect == "sqlite" else url.render_as_string(hide_password=False)
    child = [sys.executable, "-m", "tests.gateway.events.crash_child", store.dialect, target, "r", when]
    finished = subprocess.run(child, cwd=ROOT, capture_output=True, text=True, timeout=120, check=False)
    assert finished.returncode == -signal.SIGKILL, finished.stderr


def _held(store: Store) -> int:
    team = ensure_window(store.db, "team", "day", 100_000)
    assert (
        budgets.reserve(store.db.connection, "r", [team], HOLD, expires_at=10**12).outcome is budgets.Outcome.ADMITTED
    )
    store.db.commit()
    return team


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL is POSIX")
def test_killed_after_commit_the_bill_and_its_events_survive_once(store: Store) -> None:
    team = _held(store)
    _settle_and_die(store, "after_commit")

    assert window(store.db, team) == {"spent": SETTLED_MICROS, "reserved": 0, "overage": 0}
    assert counts(store.db) == WRITTEN
    (entry,) = pending(store.db.connection)
    assert (entry.reservation_id, entry.kind) == ("r", "settle")
    assert not budgets.settle(store.db.connection, "r", SETTLED_MICROS, sink=sink_for(CALL))
    assert counts(store.db) == WRITTEN
    assert audit(store.db) == []


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL is POSIX")
def test_killed_before_commit_nothing_is_billed_and_the_retry_posts_once(store: Store) -> None:
    team = _held(store)
    _settle_and_die(store, "before_commit")

    assert window(store.db, team) == {"spent": 0, "reserved": HOLD, "overage": 0}
    assert counts(store.db) == dict.fromkeys(WRITTEN, 0)
    assert budgets.settle(store.db.connection, "r", SETTLED_MICROS, sink=sink_for(CALL))
    assert counts(store.db) == WRITTEN
    assert window(store.db, team)["spent"] == SETTLED_MICROS
    assert audit(store.db) == []
