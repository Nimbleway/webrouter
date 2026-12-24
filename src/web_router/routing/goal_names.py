"""A goal under both its names, ``optimize_for`` and the older ``prefer``, on the contract's types and on the wire."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from web_router.constants_prefer import WHY_OPTIMIZE_FOR
from web_router.constants_remote import OPTIMIZE_FOR_KEY, PREFER_KEY
from web_router.types_decision import GOAL_OF, KNOWN_GOALS, PREFER_OF, OptimizeFor, is_goal

if TYPE_CHECKING:
    from web_router.routing.contract import RouteDecision, RouteRequest


def goal_of(named: RouteRequest | RouteDecision) -> OptimizeFor | None:
    """The goal ``named`` carries under either name; ``None`` for neither, or for an unknown ``prefer``."""
    if named.optimize_for is not None:
        return named.optimize_for
    return next((goal for older, goal in GOAL_OF.items() if older == named.prefer), None)


def _name_older(named: RouteRequest | RouteDecision) -> None:
    """Set ``prefer`` to the older value of ``named``'s ``optimize_for``, when it has one.

    Raises:
        ValueError: for an ``optimize_for`` that is not one of the four goals.
    """
    if named.optimize_for is None:
        return
    if not is_goal(named.optimize_for):
        why = WHY_OPTIMIZE_FOR.format(known=KNOWN_GOALS, got=named.optimize_for)
        raise ValueError(f"optimize_for {why}")
    object.__setattr__(named, "prefer", PREFER_OF[named.optimize_for])


def _goal_named(body: dict[str, Any], goal: OptimizeFor | None) -> dict[str, Any]:
    """``body`` with ``goal`` as its ``optimize_for``, and neither name when unset: the payload a peer got before."""
    body = {**body, OPTIMIZE_FOR_KEY: goal}
    return {key: value for key, value in body.items() if value is not None or key not in (PREFER_KEY, OPTIMIZE_FOR_KEY)}
