"""What a router is shown for a routed call, and how its answer orders the call: the attached router's setup.

Experimental. :class:`RouterSetup` holds the attached router, the tools it is
asked about, whether it is shown vendor modes, and the URL checks; both
routers mix it in through :mod:`web_router.routing.routed`, which runs every
routable call through it.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, TypeVar

from pydantic import BaseModel

from web_router._urls import urls_in
from web_router.constants import PROVIDER_AUTO
from web_router.constants_invoke import ROUTER_URL_POLICY_ATTR
from web_router.providers._runtime import Runtime
from web_router.routing.attempts import CallRoute
from web_router.routing.candidates import REQUEST_OF, CandidateSet, build_candidates
from web_router.routing.contract import Budget, OptimizeFor, RouteRequest, ToolName
from web_router.routing.cost_order import cost_route
from web_router.routing.decide import decided
from web_router.routing.effort_call import Only, unrouted
from web_router.routing.goal import goal_router
from web_router.routing.invoke import AttachedRouter, RouterLike, RouterOutcome
from web_router.routing.merge_urls import UrlCheck
from web_router.routing.price_snapshot import PriceSnapshot, pinned_snapshot, snapshot_in_force
from web_router.routing.pricing import MeasuredCosts, measured_costs
from web_router.routing.record import prompt_of
from web_router.routing.request_modes import runnable
from web_router.routing.route_tools import (
    ALL_TOOLS,
    checked_extra_modes,
    checked_measured_costs,
    checked_route_modes,
    checked_route_tools,
)
from web_router.routing.router_owner import RouterOwner
from web_router.routing.url_policy import UrlPolicy, screened, url_check
from web_router.spend_record import SpendSinkHolder
from web_router.types import NormalizedRequest
from web_router.types_decision import DecisionRecord

_ResponseT = TypeVar("_ResponseT", bound=BaseModel)
_RequestT = TypeVar("_RequestT", bound=NormalizedRequest)


@dataclass(frozen=True)
class Asked:
    """A call a router is asked about: the router, what it is shown, and the candidates behind that."""

    router: AttachedRouter
    req: RouteRequest
    found: CandidateSet


TOOL_OF: dict[type[NormalizedRequest], ToolName] = {cls: tool for tool, cls in REQUEST_OF.items()}
"""The tool a request is for, read from its type."""


_NONE_MEASURED: MeasuredCosts = MappingProxyType({})
"""No measured costs: what a call the router is not asked about is priced with."""


class RouterSetup(RouterOwner, SpendSinkHolder):
    """The attached router and the tools it is consulted on, shared by both routers."""

    _router: AttachedRouter | None = None
    _route_tools: frozenset[ToolName] = ALL_TOOLS
    _route_modes: bool = False
    _extra_modes: Mapping[str, tuple[str, ...]] = MappingProxyType({})
    """The vendor modes the router asks to be shown beyond a backend's offers: its ``extra_modes``."""
    _measured_costs: MeasuredCosts = MappingProxyType({})
    """What the router measured for what the price list cannot price: its ``measured_costs``, used for its calls."""
    _url_check: UrlCheck | None = None
    _router_url_check: UrlCheck | None = None
    """The check on the URLs a router sets: the caller's ``url_policy``, else the router's ``min_url_policy``."""
    _runtime: Runtime | None = None
    """The router's cooldowns and ``max_concurrency`` cap, lent to every call it routes; set by its constructor."""

    def _attach_router(
        self,
        router: RouterLike | str | None,
        route_tools: Collection[ToolName] | None,
        fail_on_router_error: bool,
        url_policy: UrlPolicy | None = None,
        router_config: Mapping[str, Any] | None = None,
        route_modes: bool | None = None,
    ) -> None:
        """Attach the router, last in a constructor: a refusal after it must close a router built by name.

        Raises:
            ConfigurationError: for a ``router`` in neither form nor a registered name, ``router_config`` without a
                name, a ``route_tools`` -- the caller's, or the one the router declares -- naming something else,
                a ``route_modes`` that is not a bool, a router's ``extra_modes`` that is no mapping of backend to mode
                ids, a router's ``measured_costs`` that is no mapping of (method, backend, mode) to a cost, or an
                unknown ``url_policy``.
        """
        self._url_check = url_check(url_policy)
        # Checked once, before a router is built by name, and that result kept: the caller's value is not read again.
        callers = None if route_tools is None else checked_route_tools(route_tools)
        modes = None if route_modes is None else checked_route_modes(route_modes)
        with self._built(router, router_config) as attached:
            self._route_tools = checked_route_tools(None, attached) if callers is None else callers
            self._route_modes = checked_route_modes(None, attached) if modes is None else modes
            self._extra_modes = {} if modes is False else checked_extra_modes(attached)
            self._measured_costs = MappingProxyType(checked_measured_costs(attached))
            self._router = None if attached is None else AttachedRouter(attached, fail_on_error=fail_on_router_error)
            floor = getattr(attached, ROUTER_URL_POLICY_ATTR, None) if url_policy is None else url_policy
            self._router_url_check = url_check(floor)

    @contextmanager
    def _priced(
        self, tool: str | None = None, chain: Any = None, snapshot: PriceSnapshot | None = None
    ) -> Iterator[PriceSnapshot]:
        """The router's measured costs in force for the block, and ``snapshot`` (else the one in force) pinned.
        With no ``tool``, for ``plan()`` and ``run()``; for a method's own call, only when the router routes it
        (:meth:`_routes`), so a direct call it is never asked about, or one pinned to a backend, is priced from the
        list alone, even inside another router's call (an enclosing router's costs are cleared)."""
        costs = _NONE_MEASURED if tool is not None and not self._routes(tool, chain) else self._measured_costs
        with measured_costs(costs), pinned_snapshot(snapshot or snapshot_in_force()) as pinned:
            yield pinned

    def _routes(self, tool: str | None, chain: Any) -> bool:
        """Whether the router is asked about a method's own call: one of its ``route_tools``, on ``auto``."""
        if self._router is None or tool is None or tool not in self._route_tools:
            return False
        return getattr(chain, "name", None) == PROVIDER_AUTO

    def _screen(self, prompt: str) -> tuple[list[str], dict[str, str]]:
        """The prompt's URLs, each once, kept or refused by ``url_policy``; a name may be resolved."""
        assert self._url_check is not None  # set by every router's constructor
        return screened(list(dict.fromkeys(urls_in(prompt))), self._url_check)

    def _router_for(self, tool: ToolName, chain: Any, goal: OptimizeFor | None) -> AttachedRouter | None:
        """The router a method's own call asks: the attached one, else on ``auto`` the one for the call's goal."""
        if self._routes(tool, chain):
            return self._router
        return goal_router(goal) if getattr(chain, "name", None) == PROVIDER_AUTO else None

    def _route_request(
        self, chain: Any, request: NormalizedRequest, budget: Budget | None, goal: OptimizeFor | None = None
    ) -> Asked | None:
        """The router this call asks and what it is shown; ``None`` when the call is not routed."""
        tool = TOOL_OF.get(type(request))
        router = None if tool is None else self._router_for(tool, chain, goal)
        if tool is None or router is None:
            return None  # not one of its methods, or a named backend: nothing to order
        attached = router is self._router  # vendor modes are shown to the attached router alone
        only, modes, extra = Only(tool, chain), attached and self._route_modes, self._extra_modes if attached else {}
        found = build_candidates(only, {tool: request}, budget=budget, modes=modes, extra_modes=extra)
        if not runnable(found.candidates):
            return None
        prompt, urls = prompt_of(tool, request)
        req = RouteRequest(
            prompt=prompt,
            candidates=found.candidates,
            deadline_s=router.deadline(budget),
            urls=urls,
            budget=budget,
            pinned_tool=tool,
            optimize_for=goal,
        )
        return Asked(router, req, found)

    def _prepared(
        self,
        chain: Any,
        request: _RequestT,
        budget: Budget | None,
        routed: Asked | None,
        outcome: RouterOutcome | None,
        goal: OptimizeFor | None,
    ) -> tuple[CallRoute | None, _RequestT, DecisionRecord | None]:
        """The order in force, the request and the record: the router's merged, else the budget's effort and order."""
        merged = None if routed is None or outcome is None else self._merged(routed, outcome, request)
        if merged is not None and any(merged[0].order.values()):  # else nothing to run: the budget says why, below
            return merged
        request, mapped = unrouted(chain, request, budget)
        route, ordered = cost_route(chain, TOOL_OF[type(request)], request, budget)
        if ordered is not None:
            mapped = ordered if mapped is None else mapped.model_copy(update={"merged": ordered.merged})
        if goal == "balanced" and getattr(chain, "name", None) == PROVIDER_AUTO:  # met by the default order: say so
            mapped = (mapped or DecisionRecord()).model_copy(update={"optimize_for": goal})
        return route, request, mapped

    def _merged(
        self, routed: Asked, outcome: RouterOutcome, request: _RequestT
    ) -> tuple[CallRoute, _RequestT, DecisionRecord]:
        """The order the call runs in, its request with the options a router or the budget set, and the record."""
        caller_set = request.specified_parameters() | request.always_sent
        out = decided(
            routed.req,
            routed.found,
            outcome,
            router=routed.router.name,
            caller_set=caller_set,
            url_check=self._router_url_check,
        )
        request = request.model_copy(update=dict(out.params)) if out.params else request
        return CallRoute(order={out.tool: out.providers}, router_params=frozenset(out.params)), request, out.record
