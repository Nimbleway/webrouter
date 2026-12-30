"""A routed call: when to ask the attached router, what it is shown, and how its answer orders the call.

Experimental. The routers take :class:`SyncRouted` or :class:`AsyncRouted` as
a mixin, and every method that can be routed -- search, extract, answer,
research and browse -- runs through ``_routed`` / ``_arouted``. The router is
asked only when one is attached, the method is in ``route_tools`` (the
caller's; else the router's own ``route_tools`` attribute; else all five), and the
call goes to ``auto``: a provider the caller names, or a default that is not
``auto``, is a pinned provider and leaves nothing to order. With no router
attached a call runs exactly as it did before routers existed, unless it sets
``optimize_for``: the built-in ``optimize_for`` router then orders that call.

The router orders the backends of the method the caller called; it never
changes the method. It is shown the candidates
:func:`~web_router.routing.candidates.build_candidates` finds on the chain the
call runs on, and what it answered is merged by
:func:`~web_router.routing.decide.decided` -- the merge rule, then the
budget's research effort -- and recorded on the response's ``decision``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Any, TypeAlias, TypeVar

from pydantic import BaseModel

from web_router.hooks import acheck_response, check_response
from web_router.hooks_attempts import policed
from web_router.providers._cooldown import noting
from web_router.providers._runtime import lent
from web_router.routing.budget import budget_scope
from web_router.routing.contract import Budget, OptimizeFor
from web_router.routing.effort_call import named, with_record
from web_router.routing.in_loop import warn_if_in_loop
from web_router.routing.metered import metered
from web_router.routing.pool import limited
from web_router.routing.route_scope import logged_route
from web_router.routing.router_setup import TOOL_OF, RouterSetup
from web_router.types import NormalizedRequest

_ResponseT = TypeVar("_ResponseT", bound=BaseModel)
_RequestT = TypeVar("_RequestT", bound=NormalizedRequest)
_Again: TypeAlias = Callable[[_RequestT], _ResponseT | None]
"""The cache's lookup of a request whose options the router set: the response it holds, or None."""
_AwaitedAgain: TypeAlias = Callable[[_RequestT], Awaitable[_ResponseT | None]]


class SyncRouted(RouterSetup):
    def _routed(
        self,
        chain: Any,
        request: _RequestT,
        budget: Budget | None,
        call: Callable[[_RequestT], _ResponseT],
        goal: OptimizeFor | None = None,
        cached: Callable[[Any, _RequestT, Callable[..., _ResponseT]], _ResponseT] | None = None,
    ) -> _ResponseT:
        """Run ``call``, which calls ``chain``: the one method every routed call goes through, a cache hit included.

        ``cached`` is the cache's lookup around the call (:mod:`web_router.client_caching`), given the way to make it
        live; None for a method or a call that has none. A hit returns from here having asked no router, reserved no
        budget and called no backend; one on a request whose options the router set has asked the router.
        """
        warn_if_in_loop(TOOL_OF[type(request)])

        def live(sent: _RequestT, again: _Again[_RequestT, _ResponseT] | None = None) -> _ResponseT:
            return self._run_live(chain, sent, budget, call, goal, again)

        return live(request) if cached is None else cached(chain, request, live)

    def _run_live(
        self,
        chain: Any,
        request: _RequestT,
        budget: Budget | None,
        call: Callable[[_RequestT], _ResponseT],
        goal: OptimizeFor | None,
        again: _Again[_RequestT, _ResponseT] | None = None,
    ) -> _ResponseT:
        """Run ``call`` in ``budget``'s scope, past any cache.

        A routed call runs in the order the router chose, and its response records how. Every response
        carries what the call took and cost (:func:`~.metered.metered`). When the router set an option, ``again``
        looks the changed request up in the cache first, and what it holds is returned with this call's record.
        """
        started, tool = monotonic(), TOOL_OF[type(request)]
        with self._priced(tool, chain), policed(self._hooks, tool, request) as checked:
            request, chosen = named(chain, request, limited(budget, self))  # before the scope, which admits a named one
            with self._spending(tool), lent(self._runtime), budget_scope(budget, tool, chain, request, self) as scope:
                routed = self._route_request(chain, request, scope.budget, goal)
                outcome = None if routed is None else routed.router.call(routed.req)
                route, request, record = self._prepared(chain, request, scope.budget, routed, outcome, goal)
                if again is not None and route is not None and route.router_params:
                    held = again(request)
                    if held is not None:
                        return with_record(held, record)
                with logged_route(scope, route) as logged, noting(self._runtime, chain) as noted:
                    answered = logged.settle(with_record(noted(call(request)), record or chosen))
            answered = self._spent(metered(answered, tool, request, started), tool)
        return check_response(self._hooks, checked, answered)


class AsyncRouted(RouterSetup):
    async def _arouted(
        self,
        chain: Any,
        request: _RequestT,
        budget: Budget | None,
        call: Callable[[_RequestT], Awaitable[_ResponseT]],
        goal: OptimizeFor | None = None,
        cached: Callable[[Any, _RequestT, Callable[..., Awaitable[_ResponseT]]], Awaitable[_ResponseT]] | None = None,
    ) -> _ResponseT:
        """Await ``call``, which calls ``chain``, as :meth:`SyncRouted._routed` runs it."""

        async def live(sent: _RequestT, again: _AwaitedAgain[_RequestT, _ResponseT] | None = None) -> _ResponseT:
            return await self._arun_live(chain, sent, budget, call, goal, again)

        return await (live(request) if cached is None else cached(chain, request, live))

    async def _arun_live(
        self,
        chain: Any,
        request: _RequestT,
        budget: Budget | None,
        call: Callable[[_RequestT], Awaitable[_ResponseT]],
        goal: OptimizeFor | None,
        again: _AwaitedAgain[_RequestT, _ResponseT] | None = None,
    ) -> _ResponseT:
        """Await ``call`` past any cache, as :meth:`SyncRouted._run_live` runs it."""
        started, tool = monotonic(), TOOL_OF[type(request)]
        with self._priced(tool, chain), policed(self._hooks, tool, request) as checked:
            request, chosen = named(chain, request, limited(budget, self))  # before the scope, which admits a named one
            with self._spending(tool), lent(self._runtime), budget_scope(budget, tool, chain, request, self) as scope:
                routed = self._route_request(chain, request, scope.budget, goal)
                outcome = None if routed is None else await routed.router.acall(routed.req)
                route, request, record = self._prepared(chain, request, scope.budget, routed, outcome, goal)
                if again is not None and route is not None and route.router_params:
                    held = await again(request)
                    if held is not None:
                        return with_record(held, record)
                with logged_route(scope, route) as logged, noting(self._runtime, chain) as noted:
                    answered = logged.settle(with_record(noted(await call(request)), record or chosen))
            answered = self._spent(metered(answered, tool, request, started), tool)
        return await acheck_response(self._hooks, checked, answered)
