"""``optimize_for`` on one call: the goal checked, and the router that orders by it when none is attached.

Experimental. An attached router that is asked about the call is shown the goal
(:attr:`~.contract.RouteRequest.optimize_for`) and orders by it. A call no
router is asked about is ordered by the built-in ``optimize_for`` router instead,
for that call alone. ``balanced`` is the default order, so it needs none.
"""

from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING, TypedDict

from web_router.constants_prefer import WHY_OPTIMIZE_FOR
from web_router.exceptions_typed import InvalidParameterError
from web_router.routing.contract import OptimizeFor
from web_router.routing.invoke import AttachedRouter
from web_router.types_decision import KNOWN_GOALS, PREFER_OF, is_goal

if TYPE_CHECKING:
    from web_router.routing.optimize_for import OptimizeForRouter


def checked_goal(optimize_for: object) -> OptimizeFor | None:
    """A call's ``optimize_for``, or ``None`` when it sets none.

    Raises:
        InvalidParameterError: for anything but one of the four goals.
    """
    if optimize_for is None or is_goal(optimize_for):
        return optimize_for
    reason = WHY_OPTIMIZE_FOR.format(known=KNOWN_GOALS, got=optimize_for)
    raise InvalidParameterError("optimize_for", reason, allowed=list(PREFER_OF))


class GoalOption(TypedDict, total=False):
    """``optimize_for`` as a keyword to pass on, absent when the call sets none."""

    optimize_for: OptimizeFor


def goal_option(goal: OptimizeFor | None) -> GoalOption:
    """``goal`` to pass to ``plan``: left out when unset, so a subclass whose ``plan`` predates it keeps working."""
    return {} if goal is None else {"optimize_for": goal}


@cache
def goal_ranking(goal: OptimizeFor | None) -> OptimizeForRouter | None:
    """The built-in router that ranks by ``goal``; ``None`` for no goal or ``balanced``, the default order."""
    if goal is None or goal == "balanced":
        return None
    from web_router.routing.optimize_for import OptimizeForRouter  # built on first use, as a router by name is

    return OptimizeForRouter(goal, route_modes=False)


@cache
def goal_router(goal: OptimizeFor | None) -> AttachedRouter | None:
    """:func:`goal_ranking` as the router a call is ordered by when no other is asked."""
    ranking = goal_ranking(goal)
    return None if ranking is None else AttachedRouter(ranking)
