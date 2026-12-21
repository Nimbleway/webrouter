"""The Gateway's settlement and recovery, each posting through the test event store."""

from __future__ import annotations

from tests.gateway.accounting.admission import Fault
from tests.gateway.accounting.db import Db
from tests.gateway.accounting.schema import record
from web_router_gateway import budgets
from web_router_gateway.budgets import ORPHAN_GRACE_SECONDS

__all__ = ["ORPHAN_GRACE_SECONDS", "post_verified", "recover_orphans", "release", "renew", "settle"]


def settle(db: Db, reservation_id: str, actual: int, *, fault: Fault = None) -> bool:
    return budgets.settle(db.connection, reservation_id, actual, sink=record, hook=fault)


def release(db: Db, reservation_id: str) -> bool:
    return budgets.release(db.connection, reservation_id, sink=record)


def renew(db: Db, reservation_id: str, lease_until: int) -> bool:
    return budgets.renew(db.connection, reservation_id, lease_until)


def recover_orphans(db: Db, now: int) -> list[str]:
    return budgets.recover_orphans(db.connection, now, sink=record)


def post_verified(db: Db, reservation_id: str, actual: int) -> bool:
    return budgets.post_verified(db.connection, reservation_id, actual, sink=record)
