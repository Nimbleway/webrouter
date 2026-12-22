"""``optimize_for`` on one call: the goal checked, and the router that orders by it when none is attached.

Experimental. An attached router that is asked about the call is shown the goal
(:attr:`~.contract.RouteRequest.optimize_for`) and orders by it. A call no
router is asked about is ordered by the built-in ``preferred`` router instead,
for that call alone. ``balanced`` is the default order, so it needs none.
"""

from __future__ import annotations

from functools import cache
from typing import cast

from web_router.constants_prefer import WHY_OPTIMIZE_FOR
from web_router.exceptions_typed import InvalidParameterError
from web_router.routing.contract import OptimizeFor
from web_router.routing.invoke import AttachedRouter
from web_router.types_decision import PREFER_OF


def checked_goal(optimize_for: object) -> OptimizeFor | None:
    """A call's ``optimize_for``, or ``None`` when it sets none.

    Raises:
        InvalidParameterError: for anything but one of the four goals.
    """
    if optimize_for is None or (isinstance(optimize_for, str) and optimize_for in PREFER_OF):
        return cast("OptimizeFor | None", optimize_for)
    known = list(PREFER_OF)
    reason = WHY_OPTIMIZE_FOR.format(known=", ".join(map(repr, known)), got=optimize_for)
    raise InvalidParameterError("optimize_for", reason, allowed=known)


def goal_router(goal: OptimizeFor | None) -> AttachedRouter | None:
    """The router that orders a call by ``goal`` when no other is asked; ``None`` for the default order."""
    return None if goal is None or goal == "balanced" else _ordering(goal)


@cache
def _ordering(goal: OptimizeFor) -> AttachedRouter:
    from web_router.routing.preferred import PreferredRouter  # built on first use, as a router by name is

    return AttachedRouter(PreferredRouter(optimize_for=goal, route_modes=False))
