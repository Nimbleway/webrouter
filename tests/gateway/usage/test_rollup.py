"""Daily totals equal the committed spend, however the roll-up is batched, interrupted or repeated."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from sqlalchemy import event

from tests.gateway.accounting.audit import window
from tests.gateway.accounting.db import Store
from tests.gateway.usage.helpers import CALL, DAY, HOLD, NEXT_DAY, catch_up, charge, hold, on, recover, totals
from web_router_gateway import budgets
from web_router_gateway.usage import roll_up


def _every_kind_of_posting(store: Store) -> int:
    """A settlement, a release, an unconfirmed orphan and one a late settlement corrects; five entries."""
    charge(store, "settled", 700, on(DAY))
    hold(store, "released")
    assert budgets.release(store.db.connection, "released", sink=on(DAY))
    recover(store, "orphan", on(DAY, None))
    recover(store, "late", on(DAY, None))
    assert budgets.settle(store.db.connection, "late", 400, sink=on(NEXT_DAY))
    return hold(store, "still held")


@pytest.mark.parametrize("limit", [1, 100])
def test_totals_match_the_spend_whatever_the_batch_size(store: Store, limit: int) -> None:
    budget = _every_kind_of_posting(store)

    assert catch_up(store, limit) == 5

    # The release was never sent. The corrected charge belongs to its caller's team, on the day it was first charged.
    assert totals(store) == [(str(DAY), "", 1, 0, 1, HOLD), (str(DAY), "red", 2, 1_100, 0, 0)]
    assert window(store.db, budget)["spent"] == 1_100 + HOLD
    assert roll_up(store.db.connection) == 0


def test_an_interrupted_batch_leaves_nothing_and_its_replay_counts_once(store: Store) -> None:
    _every_kind_of_posting(store)

    def die(_c: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        if statement.startswith("UPDATE usage_cursor"):  # the totals are written, the cursor is not
            raise KeyboardInterrupt

    event.listen(store.engine, "before_cursor_execute", die)
    with pytest.raises(KeyboardInterrupt):
        roll_up(store.db.connection)
    event.remove(store.engine, "before_cursor_execute", die)
    assert totals(store) == []

    assert catch_up(store) == 5
    assert sum(spent + assumed for _, _, _, spent, _, assumed in totals(store)) == 1_100 + HOLD


def test_a_release_at_the_end_of_the_log_is_read_once(store: Store) -> None:
    charge(store, "r", 100, on(DAY))
    assert roll_up(store.db.connection) == 1
    hold(store, "released")
    assert budgets.release(store.db.connection, "released", sink=on(DAY))

    assert [roll_up(store.db.connection) for _ in range(2)] == [1, 0]
    assert totals(store) == [(str(DAY), "red", 1, 100, 0, 0)]


def test_concurrent_runs_count_each_entry_once(store: Store) -> None:
    for n in range(12):
        charge(store, f"r{n}", 100, on(DAY))
    workers = [store.connect() for _ in range(4)]

    with ThreadPoolExecutor(len(workers)) as pool:
        counted = list(pool.map(lambda db: sum(roll_up(db.connection, 2) for _ in range(4)), workers))

    assert sum(counted) == 12
    assert totals(store) == [(str(DAY), "red", 12, 1_200, 0, 0)]


@pytest.mark.parametrize(
    ("confirm", "spent"),
    [
        (lambda store: budgets.post_verified(store.db.connection, "r", 2_500, sink=on(NEXT_DAY, None)), 2_500),
        (lambda store: budgets.release(store.db.connection, "r", sink=on(NEXT_DAY, None)), 0),
    ],
    ids=["verified", "released"],
)
def test_an_unknown_charge_stays_apart_until_it_is_confirmed(
    store: Store, confirm: Callable[[Store], bool], spent: int
) -> None:
    recover(store, "r", on(DAY))
    catch_up(store)
    assert totals(store) == [(str(DAY), "red", 1, 0, 1, HOLD)]

    assert confirm(store)
    catch_up(store)
    assert totals(store) == [(str(DAY), "red", 1, spent, 0, 0)]


@pytest.mark.parametrize("confirmed", [HOLD // 2, HOLD + 5])
def test_a_correction_whose_first_charge_was_not_recorded_counts_in_full(store: Store, confirmed: int) -> None:
    budget = hold(store, "r")
    assert budgets.recover_orphans(store.db.connection, 10**6, sink=budgets.events.discard) == ["r"]
    assert budgets.settle(store.db.connection, "r", confirmed, sink=on(DAY, CALL))
    assert catch_up(store) == 1
    assert totals(store) == [(str(DAY), "red", 1, confirmed, 0, 0)]
    assert window(store.db, budget)["spent"] == confirmed


def test_a_batch_that_could_never_finish_is_refused(store: Store) -> None:
    charge(store, "r", 100, on(DAY))
    with pytest.raises(ValueError, match="at least 1"):
        roll_up(store.db.connection, 0)
