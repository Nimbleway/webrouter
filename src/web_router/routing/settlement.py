"""What a budgeted call's attempts end up charged: the estimate, a backend's reported cost, or nothing.

The policy; the ledger's own steps are in :mod:`.ledger_settle`. The ledger charges each
attempt its list-price estimate when it starts. Two things then change that
charge, in the call's own cap and in every shared budget it reserves in:

- :func:`refund_unstarted`: an attempt that failed before the backend did any
  work -- the failures :func:`~web_router.providers._chain.nothing_started`
  names, a 4xx refusal or a connection never made, a backend passed over
  while it cools down after timeouts, and a backend refusing an option it does
  not map or a value it cannot take -- is charged nothing. A 404
  or 410 stays charged: a fetch backend may bill a page it found gone;
- :func:`settle_reported`: the attempt whose answer the call returns, when
  the response states its cost -- reported, or a keyless call's $0 -- is
  charged that instead of its estimate, and the attempts that read part of
  the same answer nothing, as the stated cost is all of theirs.

Only the ledger of the call the attempt was made in settles it; the calls it
is nested in, which counted it toward their own caps, are settled to match.
The decision record keeps the estimate of an answered attempt; a refunded
attempt's estimate there is ``0``, as nothing ran.
"""

from __future__ import annotations

import math
from typing import TypeGuard

from web_router.constants_cost import COST_STATED
from web_router.exceptions import UnsupportedParameterError, WebRouterError
from web_router.exceptions_policy import PolicyError, PolicyUnavailableError
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers._chain import nothing_started
from web_router.providers._cooldown import CoolingDownError
from web_router.routing.attempts import Attempt
from web_router.routing.budget_hooks import check_own
from web_router.routing.ledger import Ledger
from web_router.types_errors import TARGET_GONE_STATUSES

_REFUSED_BEFORE_SENDING = UnsupportedParameterError | InvalidParameterError | PolicyError | PolicyUnavailableError
"""An option the backend does not map, a value it cannot take (a mode clash on ``auto`` search), and a policy
hook's refusal. Each here always means nothing was sent: it is raised while the request is checked, before the
backend is called; a hook's check of the response runs after the call's budget scope has closed."""


def refund_unstarted(ledger: Ledger, call_id: str, exc: BaseException | str) -> None:
    """Charge nothing for the call's open attempt, ``call_id``, when ``exc`` proves it never started; or, when
    ``exc`` withheld an answer the backend billed, the cost that answer stated (its ``billed``).

    Only the open attempt in the call's own trail, and only by the ledger of
    the call it was made in: an enclosing call's ledger, told of a nested
    call's failure, leaves its own open attempt as it is.
    """
    billed = getattr(exc, "billed", None)
    billed = billed if _a_cost(billed) else None
    if not isinstance(exc, WebRouterError) or (billed is None and not _never_started(exc)) or not check_own(ledger)():
        return
    attempt = ledger.refund_open(call_id, billed)
    if attempt is not None:
        _match_enclosing(ledger, attempt, billed or 0.0, refunded=billed is None)


def settle_reported(ledger: Ledger, response: object, empty: bool) -> None:
    """Charge the attempt whose answer ``response`` is (``empty``: an empty one) the cost it states: reported, or a
    keyless call's $0. The attempts that read part of the same answer (an extract's retry) settle to none."""
    cost = _stated(response)
    if cost is None:
        return
    for attempt, charge in ledger.settle_answer(getattr(response, "provider", None), empty, cost):
        _match_enclosing(ledger, attempt, charge)


def _match_enclosing(ledger: Ledger, attempt: Attempt, cost: float, *, refunded: bool = False) -> None:
    """Charge ``cost`` for ``attempt`` in every enclosing call's ledger that counted it too; ``refunded`` lists it at
    $0 in their records as well, as nothing ran."""
    for enclosing in ledger.enclosing:
        enclosing.settle_counted(attempt, cost, refunded=refunded)


def _never_started(exc: WebRouterError) -> bool:
    """Whether ``exc`` proves the attempt never started: a backend passed over while it cools down, whatever status
    started the cooldown, a backend refusing an option before sending, or what :func:`nothing_started` names but a
    gone page, which a fetch backend may bill."""
    if isinstance(exc, CoolingDownError | _REFUSED_BEFORE_SENDING):
        return True
    return nothing_started(exc) and getattr(exc, "status_code", None) not in TARGET_GONE_STATUSES


def _stated(response: object) -> float | None:
    """The cost ``response`` states, reported or a keyless call's $0; ``None`` when it states none."""
    cost = getattr(response, "cost_usd", None)
    return cost if getattr(response, "cost_source", None) in COST_STATED and _a_cost(cost) else None


def _a_cost(cost: object) -> TypeGuard[float]:
    """Whether ``cost`` is one a budget can settle to: finite, 0 or more. A custom backend may state another."""
    return isinstance(cost, int | float) and not isinstance(cost, bool) and math.isfinite(cost) and cost >= 0
