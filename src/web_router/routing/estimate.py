"""What a call or a plan is estimated to cost before it runs: :class:`CostEstimate`.

Experimental. :meth:`~web_router.WebRouter.estimate` builds one by the rule a
call is charged by (:mod:`.pricing`), on the price snapshot in force
(:mod:`.price_snapshot`), so code that reserves money before a call reserves
what the call's ledger then charges. Its candidates are the attempts the call
could make, in the order it makes them; a candidate the budget or the attempt
hooks in force leave out is not one of them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from web_router.routing.contract import Candidate, ToolName


@dataclass(frozen=True, kw_only=True)
class CostEstimate:
    """A call's estimated cost: what it costs when its first attempt answers, at most, and what is unknown."""

    tool: ToolName
    """The method the call runs."""

    candidates: tuple[Candidate, ...]
    """The attempts the call could make, in order, each with its estimated cost; empty when none can run."""

    expected_usd: float | None
    """The first attempt's estimate: the cost when it answers. ``None`` when its price is unknown, none can run,
    or the router picks the first (``routed``)."""

    upper_bound_usd: float | None
    """The cost when every attempt runs and is charged: their sum. ``None`` when any price is unknown, or when
    the router asked may set options that change it (``router_may_set``): estimate its plan for a bound."""

    unpriced: tuple[str, ...]
    """The ids of the attempts whose price is unknown before the call."""

    planning_usd: float | None
    """What asking the router about the call costs, apart from the attempts: ``0.0`` with no router to ask, or one
    that declares a local rule; ``None`` when the router does not declare its ``decision_cost_usd``."""

    routed: bool
    """Whether the router is asked about the call: ``candidates`` are then what it is shown, in no set order."""

    router_may_set: tuple[str, ...]
    """The options the router asked about the call may set, which the estimate cannot price; empty when no
    router is asked, as for a plan, whose options are already set."""

    price_version: str
    """The version of the price snapshot every figure here comes from; a call run under it charges by the same."""


def estimated(
    tool: ToolName,
    candidates: Iterable[Candidate],
    planning_usd: float | None,
    price_version: str,
    *,
    routed: bool = False,
    router_may_set: tuple[str, ...] = (),
) -> CostEstimate:
    """The estimate of a call of ``tool`` that tries ``candidates`` in order."""
    ordered = tuple(candidates)
    costs = [one.est_cost_usd for one in ordered]
    unpriced = tuple(one.id for one in ordered if one.est_cost_usd is None)
    return CostEstimate(
        tool=tool,
        candidates=ordered,
        expected_usd=costs[0] if costs and not routed else None,
        upper_bound_usd=None if unpriced or router_may_set else sum(cost or 0.0 for cost in costs),
        unpriced=unpriced,
        planning_usd=planning_usd,
        routed=routed,
        router_may_set=router_may_set,
        price_version=price_version,
    )
