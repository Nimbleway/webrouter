"""The built-in ``optimize_for`` router: every call's backends by a goal, no model asked.

Experimental. ``OptimizeForRouter(goal)`` -- ``router="optimize_for"`` with
``router_config={"optimize_for": ...}`` -- orders the candidates of each method by
its goal (:mod:`.prefer_order`): ``cost`` by estimated cost, a $0
backend first; ``speed`` by measured p90 latency; ``quality`` by the scores it
holds (:mod:`.accuracy`): yours, or by default the shipped ones for search
and answer. An unknown estimate or score goes
last, ties keep the static order, and under a cost cap a backend with no known
price never runs at all. It needs no key and calls nothing.

At ``cost``, beside a cost cap, it suits a batch where every cent counts:
unlike ``auto``'s default order under a budget, which orders by cost only among
backends whose measured accuracy is within the noise floor of each other, it
puts price first whatever the backends score.
"""

from __future__ import annotations

from collections import defaultdict

from web_router.constants_merge import LAST_RESORT_TOOL
from web_router.constants_prefer import (
    BALANCED_REASON,
    MSG_ACCURATE_NEEDS_SCORES,
    OPTIMIZE_FOR_ROUTER_NAME,
    PREFERRED_REASON,
    PREFERRED_TIMEOUT_S,
    WHY_OPTIMIZE_FOR,
)
from web_router.exceptions import ConfigurationError
from web_router.routing.accuracy import AccuracyLike, AccuracyScores, accuracy_scores, live_scores, scoped
from web_router.routing.contract import Candidate, OptimizeFor, Prefer, RouteDecision, RouteRequest, ToolName
from web_router.routing.prefer_order import preferred_candidates
from web_router.routing.request_modes import backends, backends_only
from web_router.routing.route_tools import asked_for, checked_route_modes
from web_router.types_decision import GOAL_OF, KNOWN_GOALS, PREFER_OF, is_goal


class OptimizeForRouter:
    """Orders each call's backends by a goal: cost, speed or quality; ``balanced`` keeps the default order.

    Does not choose a method: ``plan()`` and ``run()`` default to search even for a URL prompt,
    unless the caller names a method (for example, ``tool="extract"``).
    """

    decision_cost_usd = 0.0  # a local rule: deciding costs nothing
    timeout_s = PREFERRED_TIMEOUT_S

    def __init__(
        self,
        optimize_for: OptimizeFor,
        accuracy: AccuracyLike | None = None,
        route_modes: bool | None = None,
    ) -> None:
        """
        Args:
            optimize_for: ``"balanced"``, ``"cost"``, ``"speed"`` or ``"quality"``.
            accuracy: The scores ``quality`` ranks by, a call's own included, or the path of a JSON file of them
                (:mod:`.accuracy`); unset, the shipped scores for search and answer.
            route_modes: Whether it is shown vendor modes; by default, at ``quality`` when ``accuracy`` scores one,
                and then ranks them only for a ``quality`` goal.

        Raises:
            ConfigurationError: for an unknown goal, scores :func:`~.accuracy.accuracy_scores` refuses, or a
                ``route_modes`` that is not a bool.
        """
        if not is_goal(optimize_for):
            raise ConfigurationError(f"optimize_for {WHY_OPTIMIZE_FOR.format(known=KNOWN_GOALS, got=optimize_for)}")
        self.optimize_for: OptimizeFor = optimize_for
        self.prefer = PREFER_OF[optimize_for]
        self.router_name = OPTIMIZE_FOR_ROUTER_NAME
        self._accuracy = accuracy_scores(accuracy)
        if optimize_for == "quality" and not self.scores:
            raise ConfigurationError(MSG_ACCURATE_NEEDS_SCORES)
        # Only quality reads mode scores: at another goal, modes would change what the router ranks.
        moded = optimize_for == "quality" and any(":" in key for keys in (self.scores or {}).values() for key in keys)
        self.route_modes = moded if route_modes is None else checked_route_modes(route_modes, self)
        self._modes_by_default = route_modes is None and moded

    @property
    def scores(self) -> AccuracyScores | None:
        """Caller scores, else the shipped scores for the implementations currently registered."""
        return live_scores(self.prefer, self._accuracy)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(optimize_for={self.optimize_for!r})"

    def route(self, req: RouteRequest) -> RouteDecision:
        """Each method's candidates by the call's goal, else this router's: see :func:`ordered`; at ``balanced``,
        the method alone."""
        prefer = asked_for(req, self.optimize_for).prefer
        if prefer is None:
            return RouteDecision(
                tools=[req.pinned_tool or LAST_RESORT_TOOL], reason=BALANCED_REASON, optimize_for="balanced"
            )
        if self._modes_by_default and prefer != "accurate":
            req = backends_only(req)
        req, scores = scoped(req, prefer, self._accuracy)
        return ordered(req, prefer, scores)


def ordered(req: RouteRequest, prefer: Prefer, scores: AccuracyScores | None) -> RouteDecision:
    """Each method's candidates by ``prefer``, unknowns last; ties as offered.

    Shown vendor modes for the method the call runs -- the caller's, else search -- it answers ``attempts``
    instead: that method's backends and modes, each at its own estimate, so the method stays the one it would be.
    """
    goal = GOAL_OF[prefer]
    reason = PREFERRED_REASON.format(goal=goal)
    by_tool: dict[ToolName, list[Candidate]] = defaultdict(list)
    for candidate in req.candidates:
        by_tool[candidate.tool].append(candidate)
    tool = req.pinned_tool or LAST_RESORT_TOOL
    for tool_of, candidates in by_tool.items():
        by_tool[tool_of] = preferred_candidates(candidates, prefer, scores)
    if not all(candidate.is_backend for candidate in by_tool[tool]):
        return RouteDecision(attempts=[c.id for c in by_tool[tool]], reason=reason, optimize_for=goal)
    providers = {tool: [c.provider for c in backends(candidates)] for tool, candidates in by_tool.items()}
    return RouteDecision(providers=providers, reason=reason, optimize_for=goal)
