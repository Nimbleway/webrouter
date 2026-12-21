"""A record the checks accept fits its columns on both stores; one its columns would refuse is refused when built."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.events.helpers import attempt_rows, spend_rows
from web_router_gateway import budgets
from web_router_gateway.storage.events import AttemptRecord, CallRecord, sink_for

BIGINT_MAX = 2**63 - 1
INTEGER_MAX = 2**31 - 1
LONGEST_NAME = "k:" * 32
LONGEST_CODE = "c." * 32
LONGEST_DOMAIN = ".".join(["a" * 39] * 6) + ".com"

LARGEST = CallRecord(
    request_id=LONGEST_NAME,
    decision_id=LONGEST_NAME,
    key_id=LONGEST_NAME,
    team_id=LONGEST_NAME,
    method=LONGEST_CODE,
    selected_backend=LONGEST_CODE,
    answered_position=INTEGER_MAX,
    outcome=LONGEST_CODE,
    estimated_micros=BIGINT_MAX,
    total_ms=BIGINT_MAX,
    attempts=(AttemptRecord(LONGEST_CODE, LONGEST_CODE, LONGEST_CODE, LONGEST_NAME, BIGINT_MAX, BIGINT_MAX),),
    domains=(LONGEST_DOMAIN,),
)


@pytest.mark.parametrize(
    ("build", "field"),
    [
        (lambda: AttemptRecord(None, "failed"), "provider"),  # type: ignore[arg-type]
        (lambda: AttemptRecord("exa", None), "outcome"),  # type: ignore[arg-type]
        (lambda: CallRecord(answered_position=INTEGER_MAX + 1), "answered_position"),
        (lambda: CallRecord(answered_position=True), "answered_position"),
    ],
    ids=["no-provider", "no-outcome", "position-above-integer", "position-bool"],
)
def test_a_record_its_columns_would_refuse_is_refused_when_built(build: Callable[[], object], field: str) -> None:
    with pytest.raises(ValueError, match=f"^{field} must be"):
        build()


def test_the_largest_record_the_checks_accept_settles(store: Store) -> None:
    assert len(LONGEST_NAME) == len(LONGEST_CODE) == 64 and len(LONGEST_DOMAIN) <= 253
    team = ensure_window(store.db, "team", "day", 100_000)
    admitted = budgets.reserve(store.db.connection, "r", [team], 10_000, expires_at=2_000_000)
    assert admitted.outcome is budgets.Outcome.ADMITTED

    assert budgets.settle(store.db.connection, "r", 9_000, sink=sink_for(LARGEST))

    (event,) = spend_rows(store.db)
    assert (event["team_id"], event["answered_position"], event["total_ms"]) == (LONGEST_NAME, INTEGER_MAX, BIGINT_MAX)
    assert attempt_rows(store.db) == [
        (0, LONGEST_CODE, LONGEST_CODE, LONGEST_CODE, LONGEST_NAME, BIGINT_MAX, BIGINT_MAX)
    ]
    assert store.db.rows("SELECT domain FROM access_events") == [(LONGEST_DOMAIN,)]
