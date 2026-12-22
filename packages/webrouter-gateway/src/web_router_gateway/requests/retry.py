"""What a retry gets when its retry key is already claimed: a refusal, a takeover, or another try.

A completed claim past its retention is dropped first: the key is free again. Otherwise different
inputs are refused before anything else, so a changed request never learns more. A claim still
under lease is in progress. An expired lease means the holder is gone: before dispatch
the retry resumes the claim; after dispatch the outcome is uncertain and stays so.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Connection, RowMapping, delete, select, update

from web_router_gateway.auth.records import utc
from web_router_gateway.requests.digest import Signature
from web_router_gateway.requests.errors import ClaimCode, ClaimError
from web_router_gateway.requests.states import Claim, ClaimState, Scope
from web_router_gateway.storage.models import request_claim as rc

if TYPE_CHECKING:
    from web_router_gateway.requests.store import ClaimStore

BLOCKED = {ClaimState.UNCERTAIN: ClaimCode.OUTCOME_UNCERTAIN, ClaimState.COMPLETED: ClaimCode.ALREADY_COMPLETED}


def resolve(store: ClaimStore, scope: Scope, body: object) -> Claim | None:
    """Raise the refusal, return a resumed claim, or ``None`` when the row changed and the caller should retry."""
    with store.engine.begin() as connection:
        outcome = _decide(store, connection, scope, body)
    # Raised only after the transaction commits, so marking a claim uncertain is never rolled back.
    if isinstance(outcome, ClaimError):
        raise outcome
    return outcome


def _decide(store: ClaimStore, connection: Connection, scope: Scope, body: object) -> Claim | ClaimError | None:
    row = _read(connection, scope)
    if row is None:
        return None
    original = str(row["request_id"])
    state, now = ClaimState(row["state"]), store.now()
    if state is ClaimState.COMPLETED and _after(now, row["retain_until"]):
        # Past retention a reused key is a new request, whatever its inputs, and may be charged again.
        connection.execute(delete(rc).where(rc.c.request_id == original, rc.c.state == state))
        return None
    signature = Signature(row["hmac_key_id"], row["request_hmac"])
    if not store.digester.matches(signature, scope.operation, body):
        return ClaimError(ClaimCode.CONFLICT, original)
    if state in BLOCKED:
        return ClaimError(BLOCKED[state], original)
    if not _after(now, row["lease_until"]):
        return ClaimError(ClaimCode.IN_PROGRESS, original)
    if state is ClaimState.DISPATCHED:
        if not _fence(connection, row, now, state=ClaimState.UNCERTAIN):
            return None
        return ClaimError(ClaimCode.OUTCOME_UNCERTAIN, original)
    token = int(row["lease_token"]) + 1
    if not _fence(connection, row, now, lease_token=token, lease_until=now + store.timing.lease):
        return None
    return Claim(original, token)


def _read(connection: Connection, scope: Scope) -> RowMapping | None:
    where = [getattr(rc.c, name) == value for name, value in scope.columns().items() if name != "team"]
    return connection.execute(select(rc).where(*where)).mappings().one_or_none()


def _fence(connection: Connection, row: RowMapping, now: datetime, **values: object) -> bool:
    """Change the row only if nobody changed it since it was read and its lease is still over (no renewal since)."""
    where = (rc.c.request_id == row["request_id"], rc.c.lease_token == row["lease_token"], rc.c.state == row["state"])
    return bool(connection.execute(update(rc).where(*where, rc.c.lease_until <= now).values(**values)).rowcount)


def _after(now: datetime, moment: datetime) -> bool:
    """Whether ``moment`` has passed; SQLite hands times back without a zone, and they are UTC."""
    return now >= (utc(moment) or moment)
