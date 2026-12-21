"""What a budgeted call (:mod:`.budget`) checks: a late start, each attempt's route, and the skips its error names."""

from __future__ import annotations

from dataclasses import replace

from web_router.constants_budget import MSG_BUDGET_SKIPPED_REST, SKIP_NO_TIME, SKIPPED
from web_router.constants_errors import MSG_GOVERNANCE_REFUSED_NAMED
from web_router.exceptions import DeadlineExceededError, WebRouterError
from web_router.exceptions_budget import BudgetExceededError
from web_router.exceptions_governance import GovernanceViolation
from web_router.providers._deadline import Deadline, current_deadline
from web_router.routing.attempt_hooks import screened
from web_router.routing.attempts import Attempt, CallRoute, current_route
from web_router.routing.budget_hooks import answered, check_own, refunds
from web_router.routing.contract import ToolName, candidate_id
from web_router.routing.ledger import Ledger
from web_router.routing.settlement import refund_unstarted
from web_router.types import NormalizedRequest


def refuse_late(ledger: Ledger, call_id: str, name: str, outside: Deadline | None) -> None:
    """Refuse the call before anything is admitted or reserved when its deadline has already passed.

    The budget's own deadline -- its time cap or the shared clock -- raises
    :class:`~web_router.BudgetExceededError`. A deadline the budget did not set,
    an enclosing call's, raises :class:`~web_router.DeadlineExceededError`, as
    the call would with no budget.
    """
    deadline = current_deadline()
    if deadline is None or deadline.left() > 0:
        return
    if deadline is outside:
        raise DeadlineExceededError(name, deadline.seconds)
    ledger.skipped[call_id] = SKIP_NO_TIME
    raise ledger.refusal()


def admitted_named(tool: ToolName, name: str, request: NormalizedRequest) -> bool:
    """Whether the route in force lets the call send the backend it named; one an ``admit`` hook refuses raises
    :class:`~web_router.GovernanceViolation`, so a caller's refusal never reads as the budget's."""
    attempt = Attempt(tool=tool, provider=name, request=request)
    if not screened(attempt):
        raise GovernanceViolation(MSG_GOVERNANCE_REFUSED_NAMED.format(attempt=attempt.id))
    route = current_route()
    return route is None or route.before_attempt is None or route.before_attempt(attempt)


def ledger_route(ledger: Ledger, held: tuple[Ledger, ...] = ()) -> CallRoute:
    """The route in force, if any, with ``ledger``'s hooks after its own: a member either refuses is never charged.

    The hook in force runs the check of every enclosing call's ledger in
    ``held``, each counting the attempt toward its own cap; when ``ledger``
    then refuses it, each takes it back. Only the innermost ledger in force
    where the attempt runs -- its own call's -- reserves it in the shared budget.
    A failure, or a retry's part of an answer, is noted in ``ledger``'s hop trail after the route's own note.
    """
    route = current_route() or CallRoute()
    outer, outer_failed = route.before_attempt, route.on_failure

    own = check_own(ledger)

    def check(attempt: Attempt) -> bool:
        return ledger.admit(attempt, reserve=own())

    def admit(attempt: Attempt) -> bool:
        if outer is None:
            return check(attempt)
        if not outer(attempt):
            return False
        if check(attempt):
            return True
        for enclosing in held:
            enclosing.undo(attempt)
        return False

    def note(tool: ToolName, provider: str, exc: BaseException | str) -> None:
        if outer_failed is not None:
            outer_failed(tool, provider, exc)
        refund_unstarted(ledger, candidate_id(tool, provider), exc)
        ledger.failed(tool, provider, exc)

    on_answer, on_refund = answered(route.on_answer, ledger), refunds(route.on_refund, ledger, own)
    return replace(route, before_attempt=admit, on_failure=note, on_answer=on_answer, on_refund=on_refund)


def name_skips(ledger: Ledger, exc: WebRouterError) -> None:
    """Say on ``exc`` which members the budget skipped after the others failed, so a cap never reads as an outage.

    Each goes into an aggregate's ``failures`` as the :class:`~web_router.BudgetExceededError` it would have raised
    alone, under the name its failures use, and the error carries a note naming them all.
    """
    if not ledger.skipped or isinstance(exc, BudgetExceededError):
        return
    failures = getattr(exc, "failures", None)
    if isinstance(failures, dict):
        for call_id, reason in ledger.skipped.items():
            failures.setdefault(call_id.partition(":")[2], BudgetExceededError({call_id: reason}))
    shown = "; ".join(SKIPPED.format(id=call_id, reason=reason) for call_id, reason in ledger.skipped.items())
    exc.add_note(MSG_BUDGET_SKIPPED_REST.format(skipped=shown))
