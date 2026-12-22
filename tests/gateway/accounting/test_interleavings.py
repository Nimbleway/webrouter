"""Random interleavings: the ledger stays consistent after every step and under concurrent churn.

Each step reserves, settles, releases, crashes mid-transaction or recovers
orphans, over holds that span a day and a month window shared by several
budgets. The seeds are fixed, so a failure replays exactly.
"""

from __future__ import annotations

import random

import pytest

from tests.gateway.accounting.admission import reserve
from tests.gateway.accounting.audit import audit
from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.conftest import Store
from tests.gateway.accounting.db import Db
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.accounting.settlement import recover_orphans, release, settle

CENT = 10_000
NOW = 1_000_000


class Crash(Exception):
    pass


def _crash(_: str) -> None:
    raise Crash


def _windows(store: Store) -> list[list[int]]:
    month = ensure_window(store.db, "org", "month", 400 * CENT)
    days = [ensure_window(store.db, f"team{n}", "day", 150 * CENT) for n in range(3)]
    return [[day, month] for day in days]


def _step(db: Db, rng: random.Random, chains: list[list[int]], name: str) -> None:
    held = [str(row[0]) for row in db.rows("SELECT id FROM budget_reservations WHERE state = 'held'")]
    action = rng.choice(["reserve", "reserve", "settle", "settle", "release", "crash", "recover"])
    hold = rng.randint(1, 40) * CENT
    try:
        if action == "reserve" or not held:
            lease = NOW + rng.choice([-3600, 3600])
            reserve(db, name, rng.choice(chains), hold, lease_until=lease)
        elif action == "settle":
            settle(db, rng.choice(held), rng.randint(0, 60) * CENT)
        elif action == "release":
            release(db, rng.choice(held))
        elif action == "crash":
            settle(db, rng.choice(held), hold, fault=_crash)
        else:
            recover_orphans(db, NOW)
    except Crash:
        pass


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_every_step_of_a_random_walk_keeps_the_ledger_consistent(store: Store, seed: int) -> None:
    rng = random.Random(seed)
    chains = _windows(store)
    for index in range(150):
        _step(store.db, rng, chains, f"r{index}")
        assert audit(store.db) == [], f"seed {seed}, step {index}"


def test_concurrent_churn_over_shared_windows_keeps_the_ledger_consistent(store: Store) -> None:
    chains = _windows(store)

    def worker(db: Db, index: int) -> None:
        rng = random.Random(index)
        for step in range(15):
            _step(db, rng, chains, f"w{index}-{step}")

    contend(store.connect, 16, worker)

    assert audit(store.db) == []
