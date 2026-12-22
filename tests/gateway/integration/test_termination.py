"""A Gateway killed at any point of a paid call loses no confirmed spend, bills nothing twice and never resends.

A child process (:mod:`.kill_child`) runs one call under a retry key and dies by SIGKILL before it claims the key,
after marking it sent but before sending, after the vendor billed but before settling, or after the bill committed.
The parent then restarts on the same store: recovery of every abandoned hold at its estimate, a verified correction
to what the vendor's books say the dead call cost, then a retry with that key. Only a call that never reached its
claim may run again; every charge is then a vendor-confirmed one.
"""

from __future__ import annotations

import json
import signal
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.integration.conftest import WIDE, Rig
from tests.gateway.integration.kill_child import CHARGE_USD, CRASHED, RETRY_KEY, SEARCH, SUBJECT
from tests.gateway.integration.trace import ledger_problems, micros, traces, violations
from tests.gateway.isolation.accounts import alias
from tests.gateway.storage.conftest import DATABASE_VARIABLE
from web_router_gateway.budgets import ORPHAN_GRACE_SECONDS, post_verified, recover_orphans
from web_router_gateway.execution.constants import HOLD_SECONDS
from web_router_gateway.requests import ClaimCode, ClaimError
from web_router_gateway.storage.events import record
from web_router_gateway.storage.store import open_store

ROOT = Path(__file__).resolve().parents[3]
ALLOWED = {WIDE.kid: (None, frozenset({alias("s2", 1)}))}
RETRIED, SENT = "retried", "sent"


def _kill(rig: Rig, point: str, books: Path) -> None:
    """Hand the store to a child that dies at ``point``, then take it back as a restarted process."""
    target = rig.target
    where = str(target.config.data_dir) if target.dialect == "sqlite" else target.environ[DATABASE_VARIABLE]
    rig.store.close()
    child = [sys.executable, "-m", "tests.gateway.integration.kill_child", target.dialect, where, point, str(books)]
    done = subprocess.run(child, cwd=ROOT, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == -signal.SIGKILL, done.stderr
    rig.store = open_store(target.config, environ=target.environ)


def _replay(vendor: FakeVendor, books: Path) -> int:
    """Book the dead process's vendor calls in this vendor's ledger; returns what the vendor billed for them."""
    calls = json.loads(books.read_text(encoding="utf-8"))
    for call in calls:
        step = Step(call["fate"], call["charge_usd"])
        vendor.ledger.book(call["provider"], call["method"], call["alias"], call["subject"], step)
    return sum(micros(call["charge_usd"]) for call in calls)


async def _retry(rig: Rig, clock: datetime) -> str:
    try:
        await rig.executor(clock=clock).run(WIDE, SEARCH, request_id=RETRIED, retry_key=RETRY_KEY)
    except ClaimError as refused:
        return str(refused.code)
    return SENT


def _reconcile(rig: Rig, clock: datetime, confirmed: int) -> list[str]:
    """Charge every abandoned hold at its estimate, then correct the dead call's to what the vendor billed."""
    now = int(clock.timestamp()) + HOLD_SECONDS + ORPHAN_GRACE_SECONDS + 1
    with rig.engine.connect() as connection:
        recovered = recover_orphans(connection, now, sink=record)
        for request_id in recovered:
            assert post_verified(connection, request_id, confirmed if request_id == CRASHED else 0, sink=record)
    return recovered


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL is POSIX")
@pytest.mark.parametrize(
    ("point", "retried", "recovered", "accepted"),
    [
        ("before_claim", SENT, [CRASHED], 1),
        ("before_send", ClaimCode.OUTCOME_UNCERTAIN, [CRASHED], 0),
        ("after_send", ClaimCode.OUTCOME_UNCERTAIN, [CRASHED], 1),
        ("after_commit", ClaimCode.OUTCOME_UNCERTAIN, [], 1),
    ],
)
async def test_a_killed_call_is_billed_what_the_vendor_confirmed_once(
    rig: Rig, vendor: FakeVendor, tmp_path: Path, point: str, retried: str, recovered: list[str], accepted: int
) -> None:
    books = tmp_path / "books.json"
    _kill(rig, point, books)
    confirmed = _replay(vendor, books)
    vendor.script("vendor-a", "search", Step.ok(CHARGE_USD))  # what a retry that is sent would be billed
    clock = datetime.now(UTC) + timedelta(hours=1)  # past the dead call's claim lease

    swept = _reconcile(rig, clock, confirmed)  # recovery runs first, so a resend after it would be billed twice
    outcome = await _retry(rig, clock)

    (trace,) = traces(vendor.ledger.calls, rig.engine, {SUBJECT: (WIDE.kid, [CRASHED, RETRIED])})
    assert (outcome, swept) == (retried, recovered)
    assert violations([trace], ALLOWED) == []
    assert ledger_problems(rig.engine) == []
    assert [call.fate for call in trace.vendor] == ["ok"] * accepted
    assert trace.charged_micros == trace.confirmed_micros == accepted * micros(CHARGE_USD)
