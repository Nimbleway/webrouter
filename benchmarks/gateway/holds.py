"""The two ways to hold money for a call with a fallback chain, on the accounting ledger.

- **Whole chain**: before the call starts, hold the price of every backend in its
  chain, since any of them could bill. Settle once, when the call ends, with what
  its attempts cost.
- **Per attempt**: before each backend is tried, hold that backend's price.
  Settle the attempt as soon as it ends, before the next one starts.

Both charge an attempt the same way. An answer costs what the vendor reported.
An HTTP error status costs nothing, so a per-attempt hold is released. A dropped
connection costs the estimate, because the vendor may have billed; the ledger's
orphan rule charges an expired hold the same way. A refused hold ends the call:
``429`` while holds take the room, ``402`` when spending does.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from benchmarks.gateway.trace import Attempt, Call, Trace, owed
from benchmarks.gateway.vendor import Seen, TraceVendor
from tests.gateway.accounting.admission import Outcome, reserve
from tests.gateway.accounting.db import Db
from tests.gateway.accounting.settlement import release, settle

from web_router import WebRouter
from web_router.exceptions import WebRouterError
from web_router.exceptions_budget import BudgetExceededError

LEASE = 10**12
"""A lease no run outlives: orphan recovery is not what this measures."""


class HoldRefused(BudgetExceededError):
    """A hold the ledger refused; raised inside the chain, it stops the call as a budget refusal does."""

    def __init__(self, outcome: Outcome) -> None:
        self.outcome = outcome
        super().__init__({"hold": f"{outcome.value} {outcome.name.lower()}"})


@dataclass
class Tally:
    """What happened to every call of a run, shared by its workers."""

    outcomes: dict[str, int] = field(default_factory=dict)
    refused: list[tuple[int, int]] = field(default_factory=list)
    """Each refused call's status, and what its unrun attempts would have cost, in micro-dollars."""
    holds: int = 0
    _guard: threading.Lock = field(default_factory=threading.Lock)

    def count(self, outcome: str) -> None:
        with self._guard:
            self.outcomes[outcome] = self.outcomes.get(outcome, 0) + 1

    def admit(self, outcome: Outcome, unrun: int) -> bool:
        """Record one hold's outcome, and for a refusal what the call still owed; whether it was admitted."""
        with self._guard:
            self.holds += 1
            if outcome is not Outcome.ADMITTED:
                self.refused.append((outcome.value, unrun))
        return outcome is Outcome.ADMITTED


@dataclass(frozen=True)
class Agent:
    """One worker: its own ledger connection and router, and the run's shared vendor, window and tally."""

    db: Db
    router: WebRouter
    vendor: TraceVendor
    trace: Trace
    window: int
    tally: Tally


def dispatch(router: WebRouter, call: Call) -> str:
    """Run the call through the router: ``answered``, ``failed`` (every backend failed) or the refusal's status."""
    try:
        router.search(call.subject)
    except HoldRefused as refused:
        return str(refused.outcome.value)
    except WebRouterError:
        return "failed"
    return "answered"


def unrun(call: Call, start: int = 0) -> int:
    """What ``call`` owes from its ``start``-th attempt on: what a refusal there kept from running."""
    return sum(owed(attempt) for attempt in call.attempts[start:])


class _Owed:
    """Whole chain: adds up what each attempt costs, to settle once at the end."""

    def __init__(self) -> None:
        self.micros = 0

    def before(self, subject: str, attempt: Attempt) -> None:
        return None

    def after(self, subject: str, attempt: Attempt, seen: Seen, charge_micros: int) -> None:
        self.micros += charge_micros


@dataclass(frozen=True)
class _AttemptHolds:
    """Per attempt: a hold before each backend, settled or released as soon as the attempt ends."""

    agent: Agent
    call: Call

    def before(self, subject: str, attempt: Attempt) -> None:
        a = self.agent
        outcome = reserve(a.db, _hold_id(subject, attempt), [a.window], attempt.estimate_micros, lease_until=LEASE)
        if not a.tally.admit(outcome, unrun(self.call, self.call.attempts.index(attempt))):
            raise HoldRefused(outcome)

    def after(self, subject: str, attempt: Attempt, seen: Seen, charge_micros: int) -> None:
        if seen is Seen.REFUSED:
            release(self.agent.db, _hold_id(subject, attempt))
        else:
            settle(self.agent.db, _hold_id(subject, attempt), charge_micros)


def _hold_id(subject: str, attempt: Attempt) -> str:
    return f"{subject}/{attempt.provider}"


def whole_chain(agent: Agent, call: Call, in_flight: Callable[[], object] | None = None) -> str:
    """``in_flight``, when given, runs once the hold is decided: the $10 scenario waits there for every agent."""
    held = reserve(agent.db, call.subject, [agent.window], agent.trace.chain_estimate(), lease_until=LEASE)
    admitted = agent.tally.admit(held, unrun(call))
    if in_flight is not None:
        in_flight()
    if not admitted:
        return str(held.value)
    owed_so_far = _Owed()
    agent.vendor.bind(owed_so_far)
    outcome = dispatch(agent.router, call)
    settle(agent.db, call.subject, owed_so_far.micros)
    return outcome


def per_attempt(agent: Agent, call: Call) -> str:
    agent.vendor.bind(_AttemptHolds(agent, call))
    return dispatch(agent.router, call)


STRATEGIES = {"whole_chain": whole_chain, "per_attempt": per_attempt}
