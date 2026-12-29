"""``estimate()`` on the routers: what a typed call or a plan would cost, priced as the call is charged.

Experimental. Kept apart so ``client.py`` stops growing. It prices without
sending anything and without asking the attached router: a typed call on
``auto`` is priced over the candidates it would offer the router, in the order
the call tries them with no router's answer (cheapest first under a cost cap);
a plan over its own order, which ``run()`` follows without routing again.
"""

from __future__ import annotations

from collections.abc import Sequence

from web_router.constants import PROVIDER_AUTO
from web_router.constants_candidates import AUTO_GETTERS
from web_router.constants_merge import ROUTER_PARAMS
from web_router.constants_routing import MSG_ESTIMATE_TARGET
from web_router.exceptions_typed import InvalidParameterError
from web_router.routing.candidates import REQUEST_OF, build_candidates
from web_router.routing.candidates_priced import Found, price_members
from web_router.routing.contract import Budget, ToolName, candidate_id
from web_router.routing.effort_call import Only, named
from web_router.routing.eligible import eligible_members, named_in
from web_router.routing.entry_names import split_entry
from web_router.routing.estimate import CostEstimate, estimated
from web_router.routing.plan_type import Plan
from web_router.routing.pool import limited
from web_router.routing.price_snapshot import PriceSnapshot, pinned_snapshot, snapshot_in_force
from web_router.routing.router_setup import TOOL_OF, RouterSetup
from web_router.types import NormalizedRequest, Provider, provider_name
from web_router.types_vendor import one_vendor


class Estimating(RouterSetup):
    """What both routers share to estimate a call before making it."""

    def estimate(
        self,
        target: Plan | NormalizedRequest,
        *,
        provider: str | Provider = PROVIDER_AUTO,
        budget: Budget | None = None,
        vendor: str | Provider | None = None,
    ) -> CostEstimate:
        """What ``target`` would cost: a plan, or a typed request sent to ``provider`` (experimental).

        Priced by the price snapshot in force (:mod:`~web_router.routing.price_snapshot`), the one a call made
        under it is charged by. Sends nothing, and never asks the attached router, not even about a plan. The
        ``admit`` hooks in force are asked about each candidate, as the call asks them, so a hook that reserves
        money should reserve only for calls it then sees settled.

        Args:
            target: A :class:`~web_router.routing.Plan`, as ``plan()`` returns it, or a
                :class:`~web_router.SearchRequest`, :class:`~web_router.ExtractRequest`, answer, research or
                browse request, as its method would send it.
            provider: For a request, the backend it is sent to; ``auto``, the default, names none. Ignored for a plan.
            vendor: The same as ``provider``, by the name to use in new code.
            budget: The call's budget: a candidate it leaves out is not estimated.

        Raises:
            InvalidParameterError: for a ``target`` that is neither.
            TypeError: for a backend in both ``provider`` and ``vendor``.
        """
        named = None if provider == PROVIDER_AUTO else provider  # the default names none, so vendor= may
        chosen = one_vendor(named, vendor)
        provider = PROVIDER_AUTO if chosen is None else chosen
        snapshot = snapshot_in_force()
        with pinned_snapshot(snapshot):  # one snapshot for every figure, as the call's ledger keeps one
            budget = limited(budget, self)  # a shared budget in force caps the estimate as it caps the call
            if isinstance(target, Plan):
                return self._estimate_plan(target, budget, snapshot)
            tool = TOOL_OF.get(type(target))
            if tool is None:
                raise InvalidParameterError("target", MSG_ESTIMATE_TARGET.format(kind=type(target).__name__))
            if provider_name(provider) != PROVIDER_AUTO:
                return self._estimate_named(tool, target, provider, budget, snapshot)
            return self._estimate_auto(tool, target, budget, snapshot, routed=True)

    def _estimate_named(
        self,
        tool: ToolName,
        request: NormalizedRequest,
        provider: str | Provider,
        budget: Budget | None,
        snapshot: PriceSnapshot,
    ) -> CostEstimate:
        """A call to a backend the caller named, never routed: priced at its pinned mode and mapped effort."""
        chain, found = getattr(self, AUTO_GETTERS[tool])(provider), Found()
        with self._priced(tool, chain):
            request, _ = named(chain, request, budget)
            price_members(tool, request, [(provider_name(provider), False)], budget, found)
        return estimated(tool, found.kept, 0.0, snapshot.version)

    def _estimate_plan(self, plan: Plan, budget: Budget | None, snapshot: PriceSnapshot) -> CostEstimate:
        """A plan, run as ``run()`` runs it: its request over the members of ``auto`` its order names, in that order,
        or ``auto``'s own order when it names none."""
        request = REQUEST_OF[plan.tool](**{k: v for k, v in plan.params.items() if v is not None})
        order = plan.providers.get(plan.tool)
        if order is None:  # run() keeps auto's own order: no cost order, even under a cost cap
            return self._estimate_auto(plan.tool, request, budget, snapshot, routed=False)
        chain = named_in(getattr(self, AUTO_GETTERS[plan.tool])(PROVIDER_AUTO), plan.tool, order)
        if chain is None:  # run() offers auto no member
            return estimated(plan.tool, [], 0.0, snapshot.version)
        with self._priced():  # the router's costs, as run() has them
            found = build_candidates(
                Only(plan.tool, chain),
                {plan.tool: request},
                budget=budget,
                extra_modes=self._plan_modes(Only(plan.tool, chain), plan.tool, request, order),
                pick_effort=False,  # run() sends a plan's request as it is
            )
        by_id = {one.id: one for one in found.candidates}
        ids = dict.fromkeys(candidate_id(plan.tool, entry) for entry in order)
        return estimated(plan.tool, [by_id[i] for i in ids if i in by_id], 0.0, snapshot.version)

    def _estimate_auto(
        self,
        tool: ToolName,
        request: NormalizedRequest,
        budget: Budget | None,
        snapshot: PriceSnapshot,
        *,
        routed: bool,
    ) -> CostEstimate:
        """``auto``'s candidates for ``request``: those the router is shown, when it is asked, priced apart with
        its decision; else in the order the call tries them unrouted (cheapest first under a cost cap). Not
        ``routed``, it is priced as ``run()`` sends a plan: its request as it is, in ``auto``'s own order."""
        chain = getattr(self, AUTO_GETTERS[tool])(PROVIDER_AUTO)
        with self._priced(tool, chain) if routed else self._priced():
            shown = self._route_request(chain, request, budget) if routed else None
            if shown is not None:  # asked only when something can run
                may_set = tuple(sorted(ROUTER_PARAMS[tool]))
                cost = shown.router.decision_cost_usd
                return estimated(
                    tool, shown.found.candidates, cost, snapshot.version, routed=True, router_may_set=may_set
                )
            found = build_candidates(Only(tool, chain), {tool: request}, budget=budget, pick_effort=routed)
        backends = {one.id: one for one in found.candidates if one.is_backend}
        order = found.cost_order.get(tool) if routed else None
        ordered = (
            list(backends.values())
            if order is None
            else [backends[i] for i in (candidate_id(tool, n) for n in order) if i in backends]
        )
        return estimated(tool, ordered, 0.0, snapshot.version)

    def _plan_modes(
        self, router: Only, tool: ToolName, request: NormalizedRequest, order: Sequence[str]
    ) -> dict[str, list[str]]:
        """Each vendor mode ``order`` names, which ``run()`` sends whatever the router's mode settings say."""
        names = {name for name, _ in eligible_members(router, tool, request)[0]}
        extra: dict[str, list[str]] = {}
        for entry in order:
            name, mode = split_entry(entry, names)
            if mode is not None:
                extra.setdefault(name, []).append(mode)
        return extra
