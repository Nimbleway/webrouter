"""Settle, release, recover orphans and post a verified difference, each exactly once.

Every path starts with one guarded ``UPDATE ... WHERE state = 'held'``: only the
transaction that changes the state goes on to move money and write the event and
outbox rows. A repeat finds no row to change and does nothing. Window rows are
then updated in ascending id order, the same order admission locks them in, so
two settlements over overlapping windows cannot deadlock.
"""

from __future__ import annotations

from tests.gateway.accounting.admission import Fault, hit
from tests.gateway.accounting.db import Db

ORPHAN_GRACE_SECONDS = 60


def _hold(db: Db, reservation_id: str) -> tuple[int, list[int]]:
    (amount,) = db.execute("SELECT amount FROM reservations WHERE id = ?", (reservation_id,)).fetchall()[0]
    rows = db.execute(
        "SELECT window_id FROM reservation_windows WHERE reservation_id = ? ORDER BY window_id", (reservation_id,)
    ).fetchall()
    return int(amount), [int(r[0]) for r in rows]


def _charge(actual: int) -> int:
    if actual < 0:
        raise ValueError(f"a charge cannot be negative: {actual}")
    return actual


def _post(db: Db, reservation_id: str, kind: str, amount: int) -> None:
    db.execute(
        "INSERT INTO spend_events (reservation_id, kind, amount) VALUES (?, ?, ?)", (reservation_id, kind, amount)
    )
    db.execute("INSERT INTO outbox (reservation_id, kind) VALUES (?, ?)", (reservation_id, kind))


def _move(db: Db, window_ids: list[int], *, spent: int, released: int, overage: int) -> None:
    for window_id in window_ids:
        db.execute(
            "UPDATE budget_windows SET spent = spent + ?, reserved = reserved - ?, overage = overage + ? WHERE id = ?",
            (spent, released, overage, window_id),
        )


def settle(db: Db, reservation_id: str, actual: int, *, fault: Fault = None) -> bool:
    """Charge ``actual`` into the windows the hold was taken in; anything above the hold is overage."""
    actual = _charge(actual)
    with db.transaction():
        changed = db.execute(
            "UPDATE reservations SET state = 'settled', actual = ? WHERE id = ? AND state = 'held'",
            (actual, reservation_id),
        ).rowcount
        if changed != 1:
            return False
        hit(fault, "after_state_change")
        amount, window_ids = _hold(db, reservation_id)
        _move(db, window_ids, spent=actual, released=amount, overage=max(0, actual - amount))
        hit(fault, "after_window_update")
        _post(db, reservation_id, "settle", actual)
    return True


def release(db: Db, reservation_id: str) -> bool:
    """Give the hold back unspent; only for work known never to have reached a vendor."""
    with db.transaction():
        changed = db.execute(
            "UPDATE reservations SET state = 'released', actual = 0 WHERE id = ? AND state = 'held'",
            (reservation_id,),
        ).rowcount
        if changed != 1:
            return False
        amount, window_ids = _hold(db, reservation_id)
        _move(db, window_ids, spent=0, released=amount, overage=0)
        _post(db, reservation_id, "release", 0)
    return True


def renew(db: Db, reservation_id: str, lease_until: int) -> bool:
    """An owner that is still working pushes its lease out, so recovery leaves the hold alone."""
    with db.transaction():
        return bool(
            db.execute(
                "UPDATE reservations SET lease_until = ? WHERE id = ? AND state = 'held'", (lease_until, reservation_id)
            ).rowcount
        )


def recover_orphans(db: Db, now: int) -> list[str]:
    """Charge each hold whose lease ended over a minute ago at its estimate, marked assumed.

    Expiry alone cannot prove the money unspent, so the hold is charged, not
    released. The guard is re-checked inside each transaction, so a lease renewed
    in between keeps its hold.
    """
    cutoff = now - ORPHAN_GRACE_SECONDS
    candidates = db.rows("SELECT id FROM reservations WHERE state = 'held' AND lease_until < ? ORDER BY id", (cutoff,))
    recovered = []
    for (reservation_id,) in candidates:
        with db.transaction():
            changed = db.execute(
                "UPDATE reservations SET state = 'settled', actual = amount, assumed = 1"
                " WHERE id = ? AND state = 'held' AND lease_until < ?",
                (reservation_id, cutoff),
            ).rowcount
            if changed != 1:
                continue
            amount, window_ids = _hold(db, reservation_id)
            _move(db, window_ids, spent=amount, released=amount, overage=0)
            _post(db, reservation_id, "settle", amount)
        recovered.append(str(reservation_id))
    return recovered


def post_verified(db: Db, reservation_id: str, actual: int) -> bool:
    """Post a vendor-confirmed charge for an assumed settlement once, into its original windows."""
    actual = _charge(actual)
    with db.transaction():
        changed = db.execute(
            "UPDATE reservations SET verified = 1, actual = ?"
            " WHERE id = ? AND state = 'settled' AND assumed = 1 AND verified = 0",
            (actual, reservation_id),
        ).rowcount
        if changed != 1:
            return False
        amount, window_ids = _hold(db, reservation_id)
        _move(db, window_ids, spent=actual - amount, released=0, overage=max(0, actual - amount))
        _post(db, reservation_id, "verify", actual - amount)
    return True
