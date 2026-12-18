"""The claim store: claim a retry key before any paid work, then move the claim along as the call runs.

``claimed`` → ``dispatched`` → ``completed``. A claim whose holder vanished before dispatch (a crash,
a restart) is taken over by the next retry once its lease runs out, under the same request ID. One
whose holder vanished after dispatch becomes ``uncertain`` and stays blocked: the provider may have
charged, so the call is never sent again. Only a ``completed`` claim is ever purged, and not before
its retention (at least 24 hours) has passed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, delete, insert, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from web_router_gateway.auth import Plane, Principal
from web_router_gateway.requests import retry
from web_router_gateway.requests.digest import RequestDigester, retry_key_hash
from web_router_gateway.requests.errors import ClaimCode, ClaimError
from web_router_gateway.requests.states import Claim, ClaimState, Scope
from web_router_gateway.storage.models import request_claim as rc
from web_router_gateway.storage.models.claims import OPERATION

DEFAULT_LEASE = timedelta(minutes=5)
MIN_RETENTION = timedelta(hours=24)
# Each pass either decides or found the row changed under it; three changes in a row means contention.
ATTEMPTS = 3


@dataclass(frozen=True)
class Timing:
    lease: timedelta = DEFAULT_LEASE
    retention: timedelta = MIN_RETENTION

    def __post_init__(self) -> None:
        if self.retention < MIN_RETENTION:
            raise ValueError("completed request claims must be kept for at least 24 hours")
        if self.lease <= timedelta(0):
            raise ValueError("a claim lease must be positive")


class ClaimStore:
    """Thread-safe: every method is one or a few short transactions, and none holds a lock in Python."""

    def __init__(
        self,
        engine: Engine,
        digester: RequestDigester,
        timing: Timing | None = None,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.engine = engine
        self.digester = digester
        self.timing = timing or Timing()
        self.now = now or (lambda: datetime.now(UTC))

    def claim(self, principal: Principal, operation: str, retry_key: str, body: object, request_id: str) -> Claim:
        """Claim the retry key for this call, or raise :class:`ClaimError` saying why it must not run."""
        if principal.plane is not Plane.DATA or not principal.team:
            raise ValueError("only a virtual key's request can claim a retry key")
        if not 0 < len(operation) <= OPERATION:
            raise ValueError(f"an operation name is 1 to {OPERATION} characters")
        scope = Scope(principal.kid, principal.team, operation, retry_key_hash(retry_key))
        try:
            for _ in range(ATTEMPTS):
                claim = self._insert(scope, body, request_id) or retry.resolve(self, scope, body)
                if claim is not None:
                    return claim
        except SQLAlchemyError:
            raise ClaimError(ClaimCode.STORE_UNAVAILABLE) from None
        raise ClaimError(ClaimCode.STORE_UNAVAILABLE)

    def dispatch(self, claim: Claim) -> None:
        """Mark the claim as sent to a provider; raises if another worker took it over first."""
        try:
            moved = self._move(claim, (ClaimState.CLAIMED,), state=ClaimState.DISPATCHED, lease_until=self._lease_end())
        except SQLAlchemyError:
            raise ClaimError(ClaimCode.STORE_UNAVAILABLE) from None
        if not moved:
            raise ClaimError(ClaimCode.IN_PROGRESS, claim.request_id)

    def renew(self, claim: Claim) -> bool:
        """Extend a long call's lease; ``False`` when the claim is no longer this holder's."""
        return self._move(claim, (ClaimState.CLAIMED, ClaimState.DISPATCHED), lease_until=self._lease_end())

    def complete(self, claim: Claim, status_code: int) -> bool:
        """Record how the call ended; an ``uncertain`` claim resolves too, since the call did end."""
        values = self._finished(status_code, None)
        return self._move(claim, (ClaimState.DISPATCHED, ClaimState.UNCERTAIN), **values)

    def reconcile(self, request_id: str, status_code: int, error_code: str | None = None) -> bool:
        """Resolve an ``uncertain`` claim once an operator has checked the provider's records.

        Its retry key then answers ``already_completed`` and, after retention, may be used again.
        """
        where = (rc.c.request_id == request_id, rc.c.state == ClaimState.UNCERTAIN)
        with self.engine.begin() as connection:
            statement = update(rc).where(*where).values(**self._finished(status_code, error_code))
            return bool(connection.execute(statement).rowcount)

    def mark_uncertain(self, claim: Claim) -> bool:
        """The call was sent and its outcome is unknown (an error, a disconnect): block every retry."""
        return self._move(claim, (ClaimState.DISPATCHED,), state=ClaimState.UNCERTAIN)

    def release(self, claim: Claim) -> bool:
        """Drop a claim whose call provably never reached a provider, so a retry may run it."""
        where = (rc.c.request_id == claim.request_id, rc.c.lease_token == claim.token)
        with self.engine.begin() as connection:
            statement = delete(rc).where(*where, rc.c.state == ClaimState.CLAIMED)
            return bool(connection.execute(statement).rowcount)

    def purge(self) -> int:
        """Delete completed claims past their retention; unresolved claims stay until someone resolves them."""
        with self.engine.begin() as connection:
            statement = delete(rc).where(rc.c.state == ClaimState.COMPLETED, rc.c.retain_until < self.now())
            return int(connection.execute(statement).rowcount)

    def _insert(self, scope: Scope, body: object, request_id: str) -> Claim | None:
        signature = self.digester.sign(scope.operation, body)
        now = self.now()
        row = {
            "request_id": request_id,
            **scope.columns(),
            "request_hmac": signature.digest,
            "hmac_key_id": signature.key_id,
            "state": ClaimState.CLAIMED,
            "lease_until": now + self.timing.lease,
            "lease_token": 1,
            "created_at": now,
            "retain_until": now + self.timing.retention,
        }
        try:
            with self.engine.begin() as connection:
                connection.execute(insert(rc).values(**row))
        except IntegrityError:
            return None  # someone holds this retry key (or, vanishingly, this request ID)
        return Claim(request_id, 1, resumed=False)

    def _move(self, claim: Claim, sources: tuple[ClaimState, ...], **values: object) -> bool:
        """One conditional update, so a holder whose claim was taken over changes nothing."""
        where = (rc.c.request_id == claim.request_id, rc.c.lease_token == claim.token, rc.c.state.in_(sources))
        with self.engine.begin() as connection:
            return bool(connection.execute(update(rc).where(*where).values(**values)).rowcount)

    def _finished(self, status_code: int, error_code: str | None) -> dict[str, object]:
        now = self.now()
        return {
            "state": ClaimState.COMPLETED,
            "completed_at": now,
            "status_code": status_code,
            "error_code": error_code,
            "retain_until": now + self.timing.retention,
        }

    def _lease_end(self) -> datetime:
        return self.now() + self.timing.lease
