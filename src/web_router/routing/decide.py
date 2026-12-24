"""From candidates and a router's outcome to what a call runs: the method, its backends, its options, its record.

Experimental. The one path a routed call and :meth:`~web_router.WebRouter.plan`
share: :func:`static_order` reads the candidate builder's order -- under a cost
cap, ``auto``'s cost order for each method the router ranks no backend of,
and by the call's own goal when it sets one --
:func:`~web_router.routing.merge.merge` merges the router's decision into it,
and :func:`decided` keeps the research effort the candidates were priced at,
unless the router set one, and writes the decision record, stamped with a fresh
``decision_id``. Nothing here sends or waits.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from web_router._urls import shown
from web_router.constants_merge import MSG_UNKNOWN_ID, ROUTER_TIMEOUT
from web_router.constants_params import PARAMS_SOURCE_ROUTER
from web_router.routing.candidates import CandidateSet
from web_router.routing.composite import decides_nothing, members_of, none_answered
from web_router.routing.contract import OptimizeFor, RouteDecision, RouteRequest, ToolName, candidate_id
from web_router.routing.goal import goal_ranking
from web_router.routing.goal_names import goal_of
from web_router.routing.invoke import RouterOutcome
from web_router.routing.merge import FallbackReason, UrlCheck, merge
from web_router.routing.merge_attempts import ranks, reasoned
from web_router.routing.merge_shape import well_formed
from web_router.routing.merge_types import Merged
from web_router.routing.record import stamp
from web_router.routing.request_modes import backends_only
from web_router.types_decision import PREFER_OF, DecisionRecord


@dataclass(frozen=True, kw_only=True)
class Decided:
    """What a call runs: the method, the backends in order, the options a router or the budget set, and the record."""

    tool: ToolName
    providers: tuple[str, ...]
    params: Mapping[str, Any] = field(default_factory=dict)
    """Kept whole, to be called with; the ``repr`` shows each URL as its scheme and host only."""
    record: DecisionRecord = field(default_factory=DecisionRecord)

    def __repr__(self) -> str:
        return f"Decided(tool={self.tool!r}, providers={self.providers!r}, params={shown(self.params)!r})"


def static_order(found: CandidateSet) -> dict[ToolName, list[str]]:
    """Each method's backends by name, in its ``auto`` order: the order with no router. Vendor modes are left out."""
    order: dict[ToolName, list[str]] = {}
    for candidate in found.candidates:
        if candidate.is_backend:
            order.setdefault(candidate.tool, []).append(candidate.provider)
    return order


def _goal_order(req: RouteRequest) -> Mapping[ToolName, Sequence[str]]:
    """Each method's backends by the call's own goal; empty with none, or ``balanced``."""
    router = goal_ranking(req.optimize_for)
    return {} if router is None else router.route(backends_only(req)).providers or {}


def _ranked(found: CandidateSet, decision: RouteDecision | None) -> set[ToolName]:
    """The methods ``decision`` ranks: those the merge keeps one of its attempts or providers of.

    Set, a decision's attempts replace its providers. A backend that was not offered, or that the decision
    itself excludes, ranks nothing; nor does a vendor mode under ``providers``, which the merge does not run by name.
    """
    if decision is None:
        return set()
    backends = {candidate.id for candidate in found.candidates if candidate.is_backend}
    named = decision.attempts or [
        cid
        for tool, names in (decision.providers or {}).items()
        for name in names
        if (cid := candidate_id(tool, name)) in backends
    ]
    excluded = reasoned(found.candidates, decision.exclude)
    return {t for t in {c.tool for c in found.candidates} if ranks(found.candidates, t, named, excluded)}


def _base_order(
    found: CandidateSet, ranked: Collection[ToolName], goal: Mapping[ToolName, Sequence[str]]
) -> dict[ToolName, list[str]]:
    """The order the merge starts from.

    A method not in ``ranked``, the ones a router's decision ranks, runs in the ``goal`` order, else the cost order a
    cost cap gives, as an unrouted call does; a router's own ranking is kept.
    """
    unranked = {tool: names for tool, names in {**found.cost_order, **goal}.items() if tool not in ranked}
    return static_order(found) | {tool: list(names) for tool, names in unranked.items()}


def _starting_order(
    req: RouteRequest, found: CandidateSet, usable: RouteDecision | None
) -> tuple[dict[ToolName, list[str]], set[ToolName]]:
    """The order the merge starts from, and the methods in it that run by the call's own goal."""
    ranked = _ranked(found, usable)
    goal = _goal_order(req) if any(c.tool not in ranked for c in req.candidates) else {}
    return _base_order(found, ranked, goal), set(goal) - ranked


def _noted(found: CandidateSet, ignored: Mapping[str, str] | None) -> dict[str, str] | None:
    """``ignored`` without the candidates the call's attempt hooks refused; ``None`` when nothing is left."""
    return {cid: why for cid, why in (ignored or {}).items() if not _refused(found, cid, why)} or None


def decided(
    req: RouteRequest,
    found: CandidateSet,
    outcome: RouterOutcome | None,
    *,
    router: str | None,
    caller_set: Collection[str] = (),
    url_check: UrlCheck | None = None,
    refused: Mapping[str, str] | None = None,
) -> Decided:
    """``outcome`` merged over ``found``'s static order, with the budget's effort, and the record of how.

    ``outcome`` is ``None`` with no router attached: the static order, the
    pinned method or ``search``. ``refused`` is what the URL policy left out
    before any candidate was built, recorded beside the budget's drops.
    """
    decision: object = RouteDecision() if outcome is None else outcome.decision
    failure = None if outcome is None else cast("FallbackReason | None", outcome.failure)
    if failure is None and none_answered(decision) == ROUTER_TIMEOUT:
        failure = ROUTER_TIMEOUT  # a composite out of time: a timeout, its members still recorded
    usable = None if failure is not None or not well_formed(decision) else decision
    order, by_goal_tools = _starting_order(req, found, usable)
    merged = merge(
        req, decision, order, failure=failure, caller_set=caller_set, url_check=url_check, requests=found.requests
    )
    params = dict(merged.params)
    fields = merged.record()
    fields["ignored"] = _noted(found, fields["ignored"])
    _with_effort(found, merged, params, fields)
    if outcome is None:
        fields["reason"] = None  # no router: the static order is no router's empty answer
    goal_met = req.optimize_for if merged.tool in by_goal_tools else _ranked_by(req, decision)
    out = DecisionRecord(
        router=router,
        prefer=None if goal_met is None else PREFER_OF[goal_met],
        optimize_for=goal_met,
        offered=[candidate.id for candidate in req.candidates],
        dropped={**(refused or {}), **found.dropped} or None,
        unmeasured=list(found.unmeasured) or None,
        router_ms=None if outcome is None else outcome.elapsed_ms,
        members=members_of(decision),
        **stamp(req.prompt),
        **fields,
    )
    return Decided(tool=merged.tool, providers=merged.providers, params=params, record=out)


def _ranked_by(req: RouteRequest, decision: object) -> OptimizeFor | None:
    """The goal a decision that decided something says it ranked by, else a ``balanced`` the call asked for, which
    any order that puts no goal first meets; ``None`` for none, or one unknown."""
    named = None if not well_formed(decision) or decides_nothing(decision) else goal_of(decision)
    return "balanced" if named is None and req.optimize_for == "balanced" else named


def _with_effort(found: CandidateSet, merged: Merged, params: dict[str, Any], fields: dict[str, Any]) -> None:
    effort = found.effort if merged.tool == "research" and "effort" not in params else None
    if effort is not None:
        # The effort the candidates were priced at: unless a router changed it, it is the one that runs.
        if effort.effort is not None:
            params["effort"] = effort.effort
        fields.update(effort.fields(), params=shown(params) or None)


def router_set(record: DecisionRecord) -> frozenset[str]:
    """The options a router set, by the record a plan carries: an attempt's vendor mode replaces some of them."""
    return frozenset(record.params or ()) if record.params_source == PARAMS_SOURCE_ROUTER else frozenset()


def _refused(found: CandidateSet, cid: str, why: str) -> bool:
    """Whether the router named ``cid``, a candidate the call's attempt hooks refused: the record names it nowhere.
    Any other id outside the candidates is still noted."""
    return cid in found.refused and why == MSG_UNKNOWN_ID.format(id=cid)
