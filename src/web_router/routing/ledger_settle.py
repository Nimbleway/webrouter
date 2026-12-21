"""How a ledger settles what its attempts are charged: a stated cost, a part of an answer, or nothing.

Apart from :mod:`.ledger` so each stays small: :class:`~.ledger.Ledger` takes
these methods from :class:`Settling`, and :mod:`.settlement` decides when each
runs. Every one takes the ledger's lock itself.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from web_router.routing.attempt_hooks import AttemptResult
from web_router.routing.attempts import Attempt
from web_router.routing.contract import candidate_id
from web_router.routing.pool import PoolChain
from web_router.routing.trail import HopTrail


@dataclass
class _Tried:
    id: str
    provider: str
    est_cost_usd: float | None
    started: float
    attempt: Attempt
    charged: float = 0.0  # what counts toward the caps: the estimate, until :mod:`.settlement` settles it
    own: bool = True  # the call's own attempt, reserved in a shared budget; else a nested call's, only counted


@dataclass
class _Raced:
    """A backend request a racing attempt (``max``) started (:mod:`.raced`), reported in that attempt's place."""

    attempt: Attempt
    est_cost_usd: float | None
    started: float
    ended: float | None = None
    cost: float | None = None  # what its response stated, if it answered with one
    error: str | None = None

    def result(self, now: float) -> AttemptResult:
        """As ``on_result`` hears it: charged what it stated, else its estimate; one still running, up to ``now``."""
        charged = self.cost if self.cost is not None else self.est_cost_usd or 0.0
        end = now if self.ended is None else self.ended
        one = self.attempt
        return AttemptResult(
            id=one.id,
            tool=one.tool,
            provider=one.provider,
            mode=one.mode,
            charged_usd=charged,
            est_cost_usd=self.est_cost_usd,
            seconds=end - self.started,
            error=self.error,
        )


class Settling:
    """The settling half of :class:`~.ledger.Ledger`, which declares this state."""

    closed: bool
    pool: PoolChain | None
    spent: float
    reserved: float
    tried: list[_Tried]
    parts: list[_Tried]
    raced: dict[int, list[_Raced]]
    aborted: str | None
    trail: HopTrail
    _lock: threading.Lock

    def contributed(self, tool: str, provider: str) -> None:
        """Note that ``provider`` read part of the answer though another member's response carries it."""
        with self._lock:
            opened, call_id = self.trail.open, candidate_id(tool, provider)
            if opened is not None and opened.id == call_id and opened.attempt is not None:
                self.parts.append(self.tried[opened.attempt])
            self.trail.answered(call_id)

    def refund_open(self, call_id: str, billed: float | None = None) -> Attempt | None:
        """Charge the open attempt, ``call_id``, nothing and list it at $0, as it never started; or ``billed``, the
        cost an answer withheld after the backend billed it stated. Its attempt, if open."""
        with self._lock:
            opened = self.trail.open
            if opened is None or opened.id != call_id or opened.attempt is None:
                return None
            tried = self.tried[opened.attempt]
            self._charge(tried, billed or 0.0)
            tried.est_cost_usd = tried.est_cost_usd if billed is not None else 0.0
            return tried.attempt

    def race(self, raced: _Raced) -> None:
        """Note a backend request the open attempt started in a race, to report in its place."""
        with self._lock:
            opened = self.trail.open
            at = len(self.tried) - 1 if opened is None or opened.attempt is None else opened.attempt
            self.raced.setdefault(at, []).append(raced)

    def raced_end(self, raced: _Raced, cost: float | None, error: str | None) -> None:
        """Note how a raced request ended: the cost its response stated, or how it failed."""
        with self._lock:
            raced.ended, raced.cost, raced.error = time.monotonic(), cost, error

    def results(self) -> list[AttemptResult]:
        """The call's own attempts, each with its charge and how it ended, for :mod:`.attempt_hooks`; a racing
        attempt as the requests it started."""
        with self._lock:
            now, own = time.monotonic(), [(at, one) for at, one in enumerate(self.tried) if one.own]
            errors = {hop.attempt: hop.why for hop in self.trail.passed if hop.attempt is not None and hop.why}
            raced = {at: [one.result(now) for one in ones] for at, ones in self.raced.items()}
            if own and self.aborted is not None:
                errors.setdefault(own[-1][0], self.aborted)  # in flight when the call ended
        ends = [later.started for _, later in own[1:]] + [now] * bool(own)  # nested ones run inside
        results: list[AttemptResult] = []
        for (at, one), end in zip(own, ends, strict=True):
            mine = AttemptResult(
                id=one.id,
                tool=one.attempt.tool,
                provider=one.provider,
                mode=one.attempt.mode,
                charged_usd=one.charged,
                est_cost_usd=one.est_cost_usd,
                seconds=end - one.started,
                error=errors.get(at),
            )
            results.extend(raced.get(at) or [mine])
        return results

    def settle_answer(self, provider: str | None, empty: bool, cost: float) -> list[tuple[Attempt, float]]:
        """Charge the attempt that answered (``provider``'s; ``empty``, an empty answer) ``cost``, and those that read
        part of its answer nothing, as ``cost`` is all of theirs. Returns each attempt with its new charge."""
        with self._lock:
            answering = self._answered(provider, empty)
            if answering is None:
                return []
            first = self.tried[answering]
            charges = [(first, cost), *((part, 0.0) for part in self.parts if part is not first)]
            for tried, charge in charges:
                self._charge(tried, charge)
            return [(tried.attempt, charge) for tried, charge in charges]

    def settle_counted(self, attempt: Attempt, cost: float, *, refunded: bool = False) -> None:
        """Charge ``cost`` for a nested call's ``attempt`` this call counted, if it did; ``refunded`` lists it at $0."""
        with self._lock:
            counted = next((tried for tried in self.tried if tried.attempt is attempt), None)
            if counted is not None:
                self._charge(counted, cost)
                counted.est_cost_usd = 0.0 if refunded else counted.est_cost_usd

    def _charge(self, tried: _Tried, cost: float) -> None:
        """Charge ``tried`` ``cost`` in place of its charge, in the cap and, for its own, the pool. Under the lock.

        A cost past the estimate is reserved without a check: it was billed."""
        delta, tried.charged = cost - tried.charged, cost
        self.spent += delta
        if self.pool is not None and tried.own:
            self.pool.adjust_charge(delta, settled=self.closed)
            if not self.closed:
                self.reserved += delta

    def _answered(self, provider: str | None, empty: bool) -> int | None:
        """The attempt whose response the call returned, ``provider``'s.

        A response with something in it is the open attempt's: ``auto`` returns it at once. An empty one is the
        first empty answer by that name ``auto`` moved past, which it held while it tried the rest; else the last
        attempt by that name, else the last tried.
        """
        opened = self.trail.open
        named = [i for i, tried in enumerate(self.tried) if tried.provider == provider]
        if not empty and opened is not None and opened.attempt in named:
            return opened.attempt
        held = [i for i in self.trail.answered_empty() if i in named]
        if held:
            return held[0]
        return named[-1] if named else (len(self.tried) - 1 if self.tried else None)
