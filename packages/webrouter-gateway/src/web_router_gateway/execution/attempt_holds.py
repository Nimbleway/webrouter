"""Hold each attempt of a call just before it is sent, and stop the chain at the first hold the ledger refuses.

The first attempt uses the hold the call reserved before its retry claim, grown to its price if the route sent a
dearer backend first than the estimate listed; each later one reserves its own, as
``<request id>:<n>``. The library asks :meth:`AttemptHolds.before` before every attempt of an ``auto`` chain and
before a named backend. That hook is synchronous, so growing the first hold and reserving a fallback's are each a
short blocking write to the ledger. A priced network router's decision is held apart, as
``<request id>:decision:<n>``, just before it is asked.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from itertools import count
from threading import Lock

from sqlalchemy import Engine

from web_router.routing import Attempt, AttemptResult
from web_router_gateway.budgets import estimate_micros, renew
from web_router_gateway.execution.constants import (
    DECIDED,
    DECISION_HOLD,
    FALLBACK_HOLD,
    HOLD_SECONDS,
    LOG_DECISION_NOT_HELD,
    MSG_DECIDED_UNSENT,
    NOT_HELD_CAP,
    NOT_HELD_SETTLED,
)
from web_router_gateway.execution.errors import ExecutionError
from web_router_gateway.execution.hold import Hold

log = logging.getLogger(__name__)

Reserve = Callable[[str, int, datetime], None]
"""Reserves a hold by id and amount at a time, or raises :class:`ExecutionError`."""


@dataclass
class Taken:
    """One hold of a call: its reservation id, its amount, and the attempt it covers (``None`` while unused)."""

    id: str
    micros: int
    attempt: str | None = None


class AttemptHolds:
    """The holds of one call: the first, taken before the claim, and one per fallback taken as it starts."""

    def __init__(
        self,
        hold: Hold,
        request_id: str,
        reserve: Reserve,
        granted: Callable[[Attempt], bool],
        release: Callable[[str], None],
        grow: Reserve,
    ) -> None:
        self.hold = hold
        self.taken = [Taken(request_id, hold.micros)]
        self.decisions: list[Taken] = []
        self.refused: ExecutionError | None = None
        self._reserve, self._granted, self._release, self._grow = reserve, granted, release, grow
        self._lock, self._closed, self._numbers = Lock(), False, count()  # numbers: one per decision, even in flight

    def decide(self, price_usd: float) -> Callable[[], None] | None:
        """Hold one decision of a priced router before it is asked, leaving the cheapest backend room under the cap.

        Returns what marks it asked, so it is charged; ``None`` when the cap or the ledger refuses it, or the call
        settled while the hold was being taken, which then gives it back.
        """
        micros = estimate_micros(Decimal(str(price_usd)))
        cheapest = min(self.hold.prices.values(), default=0)
        if self.hold.cap_micros is not None and self.spent() + micros + cheapest > self.hold.cap_micros:
            log.info(LOG_DECISION_NOT_HELD, NOT_HELD_CAP)
            return None
        taken = Taken(DECISION_HOLD.format(request_id=self.taken[0].id, n=next(self._numbers)), micros)
        try:
            self._reserve(taken.id, micros, datetime.now(UTC))
        except ExecutionError as error:  # a refusal, or a budget store that cannot be reached
            log.warning(LOG_DECISION_NOT_HELD, error.code.value)
            return None
        with self._lock:
            if not self._closed:
                self.decisions.append(taken)
                return partial(setattr, taken, "attempt", DECIDED)
        self._release(taken.id)
        log.info(LOG_DECISION_NOT_HELD, NOT_HELD_SETTLED)
        return None

    def close(self) -> list[Taken]:
        """Take no more decisions: the call is settling them. Returns those held."""
        with self._lock:
            self._closed = True
            return list(self.decisions)

    def spent(self) -> int:
        """What the call's sent attempts and asked decisions hold, counted against the per-call cap."""
        return sum(one.micros for one in [*self.taken, *self.decisions] if one.attempt is not None)

    def could_run(self, attempt: Attempt) -> bool:
        """The route's ``could_run``, which holds nothing: whether the key's grant and the hold let ``attempt`` run.

        A backend with only refused ones after it is the last, so it keeps the time left. Once one is refused, all are.
        """
        return self._price(attempt) is not None

    def before(self, attempt: Attempt) -> bool:
        """The route's ``before_attempt``: hold ``attempt``, unless :meth:`could_run` or the ledger refuses it."""
        price = self._price(attempt)
        if price is None:
            return False
        micros = self.hold.held(price)
        if self.taken[0].attempt is None:
            return self._first(attempt.id, micros)
        taken = Taken(FALLBACK_HOLD.format(request_id=self.taken[0].id, n=len(self.taken)), micros, attempt.id)
        try:
            self._reserve(taken.id, micros, datetime.now(UTC))
        except ExecutionError as error:
            return self._stop(error)
        self.taken.append(taken)
        return True

    def sent(self) -> bool:
        """Whether a backend or a decider may have been called: an attempt held, or a decision asked."""
        return any(one.attempt for one in [*self.taken, *self.decisions])

    def _stop(self, error: ExecutionError) -> bool:
        """Refuse this attempt and every later one, saying what the call already sent or had decided."""
        if any(one.attempt for one in self.taken):
            error = error.after_sending()
        elif any(one.attempt for one in self.decisions):
            error = error.after_sending(MSG_DECIDED_UNSENT)
        self.refused = error
        return False

    def _price(self, attempt: Attempt) -> int | None:
        """``attempt``'s price as sent (:meth:`Hold.sent_price`), or ``None`` when it may not run.

        The per-call cap counts what the call's earlier attempts and asked decisions hold, so together they stay
        within it.
        """
        if self.refused is not None or not self._granted(attempt):
            return None
        price = self.hold.sent_price(attempt)
        return None if price is None or self.hold.over_cap(price, self.spent()) else price

    def _first(self, attempt_id: str, micros: int) -> bool:
        """Cover the first attempt with the first hold, grown to its price when the route sent a dearer one first.

        Growing keeps one hold under the call's id, so the call never holds a price it will not send.
        """
        first = self.taken[0]
        if first.micros < micros:
            try:
                self._grow(first.id, micros, datetime.now(UTC))
            except ExecutionError as error:
                return self._stop(error)
            first.micros = micros
        first.attempt = attempt_id
        return True

    def split(self, results: tuple[AttemptResult, ...]) -> list[tuple[Taken, tuple[AttemptResult, ...]]]:
        """Each hold with the attempts it covers; a hold with none was never sent, and an unmatched one goes first."""
        parts: dict[int, list[AttemptResult]] = {n: [] for n in range(len(self.taken))}
        used: set[int] = set()
        for result in results:
            n = next((n for n, one in enumerate(self.taken) if one.attempt == result.id and n not in used), 0)
            used.add(n)
            parts[n].append(result)
        return [(one, tuple(parts[n])) for n, one in enumerate(self.taken)]


def renew_holds(engine: Engine, holds: AttemptHolds) -> None:
    """Push the expiry of each of the call's holds still held :data:`HOLD_SECONDS` out.

    Only a hold still held moves, so one already settled, given back or charged by recovery stays as it is, and a
    fallback taken later is still renewed. Each hold is its own write, in order: if one fails, those after it wait
    for the next renewal. If the store misses renewals past a hold's expiry, or the clock jumps,
    recovery may charge the running call its estimate, which its own settlement then corrects to the actual cost.
    """
    expires_at = int(datetime.now(UTC).timestamp()) + HOLD_SECONDS
    with engine.connect() as connection:
        for one in [*holds.taken, *holds.decisions]:
            renew(connection, one.id, expires_at)
