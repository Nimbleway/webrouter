"""Optional hooks on every attempt a call makes: whether it may run, and what it ran for.

Experimental. For code that runs web-router on behalf of others -- a server
that shares its routers between callers with different permissions, or one
that meters each backend call -- and needs a say over every backend a call
reaches. Hold :func:`attempt_hooks` over the calls::

    def allowed(attempt: Attempt) -> bool:
        return attempt.provider in permitted

    with attempt_hooks(admit=allowed, on_result=meter.append):
        wr.search("...")

``admit`` is asked about each candidate a router could be offered, before it
ranks them, and again before each attempt is sent: every ``auto`` member, a
member a router's decision appended, a backend the caller named, each member
``max`` races, and a ``live_data`` run. ``open_browser`` and ``call_data_api``
are not covered yet. A candidate it refuses is never offered, sent or charged,
and is named nowhere in the call's record; a refused backend the caller named fails
the call with :class:`~web_router.BudgetExceededError`. ``admit`` should only decide: it
may be asked more than once about one candidate. ``tool`` is ``live_data`` for a live data run.

``admit`` answers ``True`` to admit, ``False`` to pass the candidate over, or :class:`Deny` to stop the call:
it raises :class:`~web_router.GovernanceViolation`, and no other backend is tried. Anything else it returns
(``None``, a truthy value) or raises fails closed, as :class:`~web_router.GovernanceUnavailable`. Nothing is
sent or charged for the attempt either stops. A :class:`Deny` stops the call even for a candidate asked about
before ranking, one the call might never have tried: keep it for the request, and ``False`` for a backend.

``on_result`` receives one :class:`AttemptResult` per attempt admitted, when
the call returns or raises (one that failed before it reached its backend at no
charge; ``max`` as each member it started, :mod:`.raced`): its id, its charge and how it ended, never the request,
the response or an error's message. The charge is the backend's reported cost
where the call settled one, else the attempt's list-price estimate; a job's
later bill is not included.

Hooks set in an enclosing block still apply: an attempt runs only if every
``admit`` in force admits it, and every ``on_result`` in force hears it. An
exception a hook raises propagates from a call that answered; on a call already
raising, it is added to that error as a note, so a cancellation stays one. A
call cancelled or stopped by an error no backend raised reports its last attempt
ended by that error's class. With no hooks in force,
nothing here runs, and every call behaves exactly as it does without them.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

from web_router.constants_errors import MSG_GOVERNANCE_DENIED, MSG_GOVERNANCE_UNAVAILABLE
from web_router.exceptions_governance import GovernanceError, GovernanceUnavailable, GovernanceViolation

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt
    from web_router.routing.ledger import Ledger


@dataclass(frozen=True, kw_only=True)
class AttemptResult:
    """One attempt a call sent, as :func:`attempt_hooks`' ``on_result`` receives it."""

    id: str
    """The candidate, as ``tool:provider``, or ``tool:provider:mode`` in a vendor mode."""
    tool: str
    """The method the attempt served, ``live_data`` included."""
    provider: str
    """The backend, by registry name."""
    mode: str | None
    """The vendor mode it ran in; ``None`` for its backend's default."""
    charged_usd: float
    """What it was charged: its reported cost where settled, else its estimate; ``0.0`` when that is unknown."""
    est_cost_usd: float | None
    """Its list-price estimate; ``None`` when its price is unknown."""
    seconds: float
    """Wall-clock seconds from its start to the next attempt's start, or to the call's end."""
    error: str | None
    """How it failed: the HTTP status or the error's class name. ``None`` when it answered, empty or not."""


@dataclass(frozen=True)
class Deny:
    """What ``admit`` returns to stop the call, with why: the call raises :class:`~web_router.GovernanceViolation`."""

    reason: str


AdmitHook = Callable[["Attempt"], "bool | Deny"]
"""Asked whether a candidate may be offered or an attempt sent; ``False`` passes it over, a :class:`Deny` stops the
call."""

ResultHook = Callable[[AttemptResult], None]
"""Told about each attempt a call sent, when the call ends."""


@dataclass(frozen=True)
class _Hooks:
    admit: AdmitHook | None
    on_result: ResultHook | None


_HOOKS: ContextVar[tuple[_Hooks, ...]] = ContextVar("web_router_attempt_hooks", default=())


@contextmanager
def attempt_hooks(*, admit: AdmitHook | None = None, on_result: ResultHook | None = None) -> Iterator[None]:
    """Hold ``admit`` and ``on_result`` over the calls made inside the block, beside any already in force."""
    token = _HOOKS.set((*_HOOKS.get(), _Hooks(admit, on_result)))
    try:
        yield
    finally:
        _HOOKS.reset(token)


def hooked() -> bool:
    """Whether any hook is in force here."""
    return bool(_HOOKS.get())


def screened(attempt: Attempt) -> bool:
    """Whether every ``admit`` in force admits ``attempt``; with none, always."""
    return all(hooks.admit is None or _decided(hooks.admit, attempt) for hooks in _HOOKS.get())


def _decided(admit: AdmitHook, attempt: Attempt) -> bool:
    """``admit``'s answer on ``attempt``; raises for a :class:`Deny`, and for anything but a ``bool``."""
    try:
        decision = admit(attempt)
    except GovernanceError:
        raise
    except Exception as exc:
        detail = type(exc).__name__
        raise GovernanceUnavailable(MSG_GOVERNANCE_UNAVAILABLE.format(attempt=attempt.id, detail=detail)) from exc
    if isinstance(decision, Deny):
        raise GovernanceViolation(MSG_GOVERNANCE_DENIED.format(attempt=attempt.id, reason=decision.reason))
    if type(decision) is not bool:
        detail = type(decision).__name__
        raise GovernanceUnavailable(MSG_GOVERNANCE_UNAVAILABLE.format(attempt=attempt.id, detail=detail))
    return decision


def report(ledger: Ledger) -> None:
    """Tell every ``on_result`` in force about each attempt ``ledger``'s call sent itself."""
    listeners = [hooks.on_result for hooks in _HOOKS.get() if hooks.on_result is not None]
    if not listeners:
        return
    for result in ledger.results():
        for listener in listeners:
            listener(result)
