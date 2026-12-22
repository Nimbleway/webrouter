"""An event for every outcome of the attempt boundary, a refusal before any backend is reached included.

Experimental. Hold :func:`governance_events` over the calls to audit::

    with governance_events(audit.append), attempt_hooks(admit=allowed):
        wr.search("...")

The sink receives a :class:`GovernanceEvent` each time the ``admit`` hooks in force
(:mod:`web_router.routing.attempt_hooks`) or the budget decide on a candidate, and one for how the call ended.
A ``plan()`` is a call of its own, whose event shares its ``decision_id`` with the run's. ``estimate()`` sends
nothing and is not a call, and a submitted job is told by its start alone. ``open_browser`` and
``call_data_api`` are not covered, as the hooks do not cover them.

An event never holds the query, a URL, a list entry, content, an error's message or a hook's reason. Its ids are
made here for every run, so a :class:`~web_router.routing.Plan` run twice is two calls.

The sink is a plain function, called synchronously where the outcome is decided, so it should only record. One
that raises an ``Exception`` is logged and changes nothing about the call. With no sink in
force, a call runs as it would without this module.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from web_router.constants_errors import MSG_EVENT_SINK_FAILED
from web_router.exceptions_governance import GovernanceError, GovernanceUnavailable
from web_router.routing.attempt_hooks import hooked
from web_router.routing.attempt_hooks import screened as hooks_admit
from web_router.routing.record import error_code

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt

logger = logging.getLogger(__name__)

Outcome = Literal["admitted", "skipped", "over_budget", "refused", "check_failed", "completed", "failed"]

_CODE = re.compile(r"[\w.:+-]+", re.ASCII)
"""What a value from outside the library must look like to be kept: an id or a code, so no spaces and no URL."""
_CODE_LENGTH = 128


@dataclass(frozen=True, kw_only=True)
class GovernanceEvent:
    """One outcome: a candidate's when it has an :attr:`attempt_id`, else the whole call's."""

    call_id: str
    """The run it belongs to, new for every run."""
    tool: str | None
    """The method, ``live_data`` included; ``None`` for a ``plan()`` that pins none."""
    outcome: Outcome
    """A candidate's: ``admitted``; ``skipped``, an ``admit`` passed it over; ``over_budget``; ``refused``, an
    ``admit`` stopped the call; ``check_failed``, an ``admit`` gave no valid answer. The call's: ``completed``,
    ``failed``, ``refused`` or ``check_failed``."""
    attempt_id: str | None = None
    """The candidate's own id, new for every decision."""
    provider: str | None = None
    """The candidate's backend, by registry name."""
    mode: str | None = None
    """The vendor mode it was to run in, when it had one."""
    error: str | None = None
    """How the call ended when it raised: the HTTP status or the error's class name."""
    attempts: int | None = None
    """On the call's event, how many attempts were admitted: ``0`` when no backend was reached."""
    decision_id: str | None = None
    """The plan's ``decision_id``, for correlation only: a caller may have set it, and runs of one plan share it."""


EventSink = Callable[[GovernanceEvent], object]


@dataclass
class _Call:
    tool: str | None
    decision_id: str | None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    admitted: int = 0


_SINKS: ContextVar[tuple[EventSink, ...]] = ContextVar("web_router_governance_sinks", default=())
_CALL: ContextVar[_Call | None] = ContextVar("web_router_governance_call", default=None)


@contextmanager
def governance_events(sink: EventSink) -> Iterator[None]:
    """Send ``sink`` an event for every outcome of the calls made inside the block, beside any sink in force."""
    token = _SINKS.set((*_SINKS.get(), sink))
    try:
        yield
    finally:
        _SINKS.reset(token)


def watched() -> bool:
    """Whether a call passes the boundary even with no budget: a hook or an event sink is in force."""
    return bool(_SINKS.get()) or hooked()


@contextmanager
def call_events(tool: str | None, decision_id: str | None = None) -> Iterator[None]:
    """Hold one call of ``tool``, under an id of its own, and tell how it ended."""
    if not _SINKS.get():
        yield
        return
    call = _Call(tool, _code(decision_id))
    token = _CALL.set(call)
    outcome: Outcome = "completed"
    error = None
    try:
        yield
    except BaseException as exc:
        outcome, error = _stopped(exc) or "failed", _code(error_code(exc))
        raise
    finally:
        _CALL.reset(token)
        _tell(
            GovernanceEvent(
                call_id=call.id,
                tool=call.tool,
                outcome=outcome,
                error=error,
                attempts=call.admitted,
                decision_id=call.decision_id,
            )
        )


def correlate(decision_id: str | None) -> None:
    """Name the decision the call in flight made, on the events still to come."""
    if (call := _CALL.get()) is not None:
        call.decision_id = _code(decision_id)


def screened(attempt: Attempt) -> bool:
    """:func:`.attempt_hooks.screened`, telling what stopped ``attempt`` when a hook did."""
    try:
        allowed = hooks_admit(attempt)
    except BaseException as exc:
        # Inside a backend loop a hook's error travels wrapped (attempt_hooks.surfacing).
        _tell_attempt(attempt, _stopped(getattr(exc, "error", exc)) or "check_failed")
        raise
    if not allowed:
        _tell_attempt(attempt, "skipped")
    return allowed


def settled(attempt: Attempt, admitted: bool) -> bool:
    """``admitted``, the budget's answer on an attempt the hooks let through, told before the attempt starts."""
    if admitted and (call := _CALL.get()) is not None:
        call.admitted += 1
    _tell_attempt(attempt, "admitted" if admitted else "over_budget")
    return admitted


def _stopped(exc: object) -> Outcome | None:
    if not isinstance(exc, GovernanceError):
        return None
    return "check_failed" if isinstance(exc, GovernanceUnavailable) else "refused"


def _code(value: str | None) -> str | None:
    """``value`` when it reads as an id or a code; a plan or an error made outside the library may hold anything."""
    return value if value and len(value) <= _CODE_LENGTH and _CODE.fullmatch(value) else None


def _tell_attempt(attempt: Attempt, outcome: Outcome) -> None:
    if (call := _CALL.get()) is None:
        return
    _tell(
        GovernanceEvent(
            call_id=call.id,
            tool=attempt.tool,
            outcome=outcome,
            attempt_id=uuid.uuid4().hex,
            provider=attempt.provider,
            mode=_code(attempt.mode),
            decision_id=call.decision_id,
        )
    )


def _tell(event: GovernanceEvent) -> None:
    for sink in _SINKS.get():
        try:
            sink(event)
        except Exception as exc:  # a broken audit must not cost the caller an answer it paid for
            logger.warning(MSG_EVENT_SINK_FAILED, type(exc).__name__)
