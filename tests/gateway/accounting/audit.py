"""Read the whole ledger back and list every broken invariant; an empty list means it is consistent.

The checks, for every window:

- hard windows: ``spent + reserved <= limit + overage``;
- ``reserved`` equals the sum of the holds still in state ``held`` that cover it;
- ``spent`` equals the sum of the settle and verify events of the holds that cover it;
- ``overage`` equals the sum, per settled hold, of its charge above its hold.

And for the ledger as a whole: every spend event has exactly one outbox row with
the same reservation and kind, and the outbox holds nothing else.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from tests.gateway.accounting.db import Db


def _sums(db: Db) -> tuple[dict[int, int], dict[int, int], dict[int, int]]:
    held: dict[int, int] = defaultdict(int)
    charged: dict[int, int] = defaultdict(int)
    over: dict[int, int] = defaultdict(int)
    links = db.rows(
        "SELECT rw.window_id, r.id, r.state, r.amount_micros, r.actual_micros"
        " FROM budget_reservation_windows rw JOIN budget_reservations r ON r.id = rw.reservation_id"
    )
    events: dict[str, int] = defaultdict(int)
    for reservation_id, kind, amount in db.rows("SELECT reservation_id, kind, amount_micros FROM spend_events"):
        if kind in ("settle", "verify"):
            events[str(reservation_id)] += int(amount)
    for window_id, reservation_id, state, amount, actual in links:
        if state == "held":
            held[int(window_id)] += int(amount)
        if state == "settled":
            over[int(window_id)] += max(0, int(actual) - int(amount))
        charged[int(window_id)] += events[str(reservation_id)]
    return held, charged, over


def _outbox_problems(db: Db) -> list[str]:
    events = Counter((str(r), str(k)) for r, k in db.rows("SELECT reservation_id, kind FROM spend_events"))
    outbox = Counter(
        (str(r), str(k))
        for r, k in db.rows(
            "SELECT e.reservation_id, e.kind FROM event_outbox o JOIN spend_events e ON e.id = o.event_id"
        )
    )
    return [
        f"{key[1]} of {key[0]}: {events[key]} spend events but {outbox[key]} outbox rows"
        for key in sorted(events.keys() | outbox.keys())
        if events[key] != outbox[key]
    ]


def audit(db: Db) -> list[str]:
    held, charged, over = _sums(db)
    problems = _outbox_problems(db)
    for wid, limit, hard, spent, reserved, overage in db.rows(
        "SELECT id, limit_micros, hard, spent_micros, reserved_micros, overage_micros FROM budget_windows ORDER BY id"
    ):
        if hard and spent + reserved > limit + overage:
            problems.append(f"window {wid}: spent {spent} + reserved {reserved} > limit {limit} + overage {overage}")
        if reserved != held[wid]:
            problems.append(f"window {wid}: reserved {reserved} but open holds total {held[wid]}")
        if spent != charged[wid]:
            problems.append(f"window {wid}: spent {spent} but its events total {charged[wid]}")
        if overage != over[wid]:
            problems.append(f"window {wid}: overage {overage} but charges above holds total {over[wid]}")
    return problems


def window(db: Db, window_id: int) -> dict[str, int]:
    (row,) = db.rows(
        "SELECT spent_micros, reserved_micros, overage_micros FROM budget_windows WHERE id = ?", (window_id,)
    )
    return {"spent": int(row[0]), "reserved": int(row[1]), "overage": int(row[2])}
