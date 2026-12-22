"""Holding a call to its :class:`~web_router.Budget`.

Every method that takes ``budget=`` runs inside
:func:`budget_scope`. With no budget the scope sets nothing and the call runs
exactly as it would without one. With a budget:

- the call runs under the per-call deadline, set to ``time_limit_s``, so each
  attempt gets the time left; research and browse wait at most
  ``min(timeout, time left)``, and a time cap reached while a job runs raises
  the method's own timeout error, which carries the job's handle. The cap
  limits how long the caller waits, not what the job spends; a provider call
  that blocks past it returns late, though the built-in backends clamp each
  HTTP request to the time left (no lower than half a second for a job's);
- before each attempt -- each member of an ``auto`` chain, or the one backend
  named -- a :class:`~.ledger.Ledger` checks the estimate and the p90 against
  what is left, and skips a candidate that does not fit, recording why; an
  attempt that never started is then charged nothing, and an answer with a
  reported cost is charged that (:mod:`.settlement`);
- a call where the budget skipped every candidate raises
  :class:`~web_router.BudgetExceededError`, naming each skip;
- the response's ``decision`` carries the estimated spend, every attempt and
  every candidate moved past: skipped, failed, or answered empty.

:func:`recorded` gives a routed call with no budget the same record, from a ledger that caps nothing.

Inside a shared budget (:mod:`.pool`), a call runs here even with no
``budget=`` of its own: its budget is the tighter of the two, each attempt it
admits is reserved in the pool, and what it reserved is settled when it ends.
A call a backend makes inside another budgeted call runs here too, on a
budget that caps nothing: the enclosing call's check counts it toward that
call's cap, and it reserves its attempts in every shared budget the enclosing
calls spend from. Only the ledger of the call an attempt is made in reserves
and settles it there, so each attempt is reserved once.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Generic, TypeVar

from pydantic import BaseModel

from web_router.constants import PROVIDER_AUTO
from web_router.constants_budget import SKIP_ROUTE_REFUSED
from web_router.exceptions import WebRouterError
from web_router.governance.events import call_events, watched
from web_router.providers._chain import _empty_response
from web_router.providers._deadline import call_deadline, current_deadline, job_deadline
from web_router.routing.attempt_hooks import surfacing
from web_router.routing.attempts import call_route
from web_router.routing.budget_checks import admitted_named, ledger_route, name_skips, refuse_late
from web_router.routing.budget_hooks import LEDGERS
from web_router.routing.contract import Budget, ToolName, candidate_id
from web_router.routing.ledger import Ledger
from web_router.routing.pool import PoolChain, chain_in_force
from web_router.routing.record import prompt_of, stamp
from web_router.routing.settlement import refund_unstarted, settle_reported
from web_router.types import NormalizedRequest
from web_router.types_decision import DecisionRecord

_BackendT = TypeVar("_BackendT")
_ResponseT = TypeVar("_ResponseT", bound=BaseModel)


@dataclass(frozen=True)
class BudgetedCall(Generic[_BackendT]):
    """The backend a budgeted call runs on, and what settles its response."""

    backend: _BackendT
    ledger: Ledger | None = None
    bare: bool = False
    """Held only for the hooks or event sinks in force: its router is shown no budget, as it would be without them."""

    @property
    def budget(self) -> Budget | None:
        """The budget the call is held to: its own, tightened by a shared budget's remainder; ``None`` with neither."""
        return None if self.ledger is None or self.bare else self.ledger.budget

    def settle(self, response: _ResponseT) -> _ResponseT:
        """``response`` with its estimated spend recorded and its reported cost charged; as it came with no budget."""
        if self.ledger is None:
            return response
        empty = _empty_response(response)
        settle_reported(self.ledger, response, empty)
        if self.bare:
            return response  # metered for the hooks; the response is as it is with no budget
        decision: DecisionRecord | None = getattr(response, "decision", None)
        record = self.ledger.record(decision, answered=getattr(response, "provider", None), empty=empty)
        return response.model_copy(update={"decision": record})


@contextmanager
def budget_scope(
    budget: Budget | None,
    tool: ToolName,
    backend: _BackendT,
    request: NormalizedRequest,
    router: object = None,
    decision_id: str | None = None,
) -> Iterator[BudgetedCall[_BackendT]]:
    """Hold ``budget`` over ``backend``'s call of ``tool`` with ``request``, made inside the block.

    ``router`` is the router making the call: only a shared budget it opened applies.
    ``decision_id`` is the plan's being run, if any: the call's governance events name it.

    Raises:
        BudgetExceededError: when the budget skips every candidate, before any starts.
    """
    pool = None if router is None else chain_in_force(router)
    if pool is not None:
        budget = pool.limit(budget)
    held = LEDGERS.get()
    bare = budget is None and not held and watched()
    if budget is None and (held or bare):
        budget = Budget()  # a nested or hooked call: it caps nothing of its own, but every attempt is checked
    if budget is None:
        yield BudgetedCall(backend)
        return
    ledger = Ledger(budget, _with_enclosing(pool, held), stamp=stamp(prompt_of(tool, request)[0]), enclosing=held)
    token, raised = LEDGERS.set((*held, ledger)), None
    with call_events(tool, decision_id):  # outermost: a listener that raises as the ledger closes fails the call
        try:
            with surfacing(), _held(ledger, held, tool, backend, request) as call:
                yield replace(call, bare=bare)
        except BaseException as exc:
            raised = exc
            raise
        finally:
            LEDGERS.reset(token)
            ledger.close(raised)


def _with_enclosing(chain: PoolChain | None, held: tuple[Ledger, ...]) -> PoolChain | None:
    """``chain`` and every pool the enclosing calls in ``held`` spend from, innermost first, once each.

    The call reserves its attempts in all of them: they are made on those calls'
    behalf, whichever router makes them, and the enclosing calls reserve none.
    """
    enclosing = [pool for ledger in reversed(held) if ledger.pool is not None for pool in ledger.pool.pools]
    pools = tuple(dict.fromkeys([*(chain.pools if chain is not None else ()), *enclosing]))
    return PoolChain(pools) if pools else None


@contextmanager
def _held(
    ledger: Ledger, held: tuple[Ledger, ...], tool: ToolName, backend: _BackendT, request: NormalizedRequest
) -> Iterator[BudgetedCall[_BackendT]]:
    """The block under ``ledger``, inside the calls ``held`` holds: its deadline, its check and its refusal."""
    expires = None if ledger.pool is None else ledger.pool.expires_at()
    outside = current_deadline()
    with call_deadline(ledger.budget.time_limit_s), job_deadline(expires), call_route(ledger_route(ledger, held)):
        name = getattr(backend, "name", PROVIDER_AUTO)
        refuse_late(ledger, candidate_id(tool, name), name, outside)
        if name != PROVIDER_AUTO and not admitted_named(tool, name, request):
            # Through the same hook auto's members pass, so a route in force can refuse it too;
            # the ledger's admit, last in that hook, reserves it in a shared budget.
            ledger.skipped.setdefault(candidate_id(tool, name), SKIP_ROUTE_REFUSED)
            raise ledger.refusal()
        try:
            yield BudgetedCall(backend, ledger)
        except WebRouterError as exc:
            refund_unstarted(ledger, candidate_id(tool, name), exc)  # a named backend's refusal; auto's are noted
            if name != PROVIDER_AUTO:
                ledger.failed(tool, name, exc)
            # An `auto` chain whose every member the budget skipped ends as one with no backend
            # configured would. Nothing was sent, so that error is no cause: the budget is.
            if ledger.skipped and not ledger.tried and not ledger.sent:
                raise ledger.refusal() from None
            name_skips(ledger, exc)
            raise


@contextmanager
def recorded(scope: BudgetedCall[_BackendT]) -> Iterator[BudgetedCall[_BackendT]]:
    """``scope``; or, for a call with no budget, one whose ledger caps nothing, so its record holds what it tried."""
    if scope.ledger is not None:
        yield replace(scope, bare=False)  # a hooked call's ledger caps nothing either: it writes the record
        return
    ledger = Ledger(Budget(), enclosing=LEDGERS.get())
    with call_route(ledger_route(ledger)):
        yield replace(scope, ledger=ledger)
