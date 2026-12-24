"""Attaching and calling a router: its default time limit, the tools it is consulted on, and the messages.

Experimental: :mod:`web_router.routing` is new and may change before 1.0.
Kept apart from :mod:`web_router.constants`, so that file stops growing.
"""

from __future__ import annotations

ROUTER_TIMEOUT_S = 0.05
"""Seconds a router has to answer when it declares no ``timeout_s``: 50 ms.

The library cannot tell a local rule from a model call, so a slower router
declares its own ``timeout_s`` -- the examples do.
"""

ROUTER_TIMEOUT_ATTR = "timeout_s"
"""The attribute, on a router function or object, that declares its time limit in seconds."""

ROUTER_COST_ATTR = "decision_cost_usd"
"""The attribute, on a router function or object, that declares what one decision costs in US dollars: ``0.0``
for a local rule. Without one, the cost of asking it is unknown (``None``) in :meth:`~web_router.WebRouter.estimate`."""

MSG_ROUTER_COST = "A router's decision_cost_usd must be a finite number of US dollars, 0 or more; got {value!r}."

ROUTER_ROUTE_TOOLS_ATTR = "route_tools"
"""The attribute, on a router function or object, that declares the tools it is consulted on when the caller
passes ``route_tools=None``: a collection of tool names. A caller's ``route_tools`` always wins; a router that
declares none is consulted on all five."""

ROUTER_ROUTE_MODES_ATTR = "route_modes"
"""The attribute, on a router function or object, that declares it is shown a candidate per vendor mode when the
caller passes ``route_modes=None``: a bool. A caller's ``route_modes`` always wins; a router that declares none is
shown backends only."""

ROUTER_EXTRA_MODES_ATTR = "extra_modes"
"""The attribute, on a router function or object, that names vendor modes it is shown beyond the ones a backend
offers: per search or browse backend, mode ids such as ``parallel-turbo+fast`` (a tier at a depth) or
``browser-use-claude-sonnet-5`` (a browse agent's model). Each becomes a candidate
when the backend accepts it for the call, whatever the router's own ``route_modes`` says; a caller's
``route_modes=False`` turns them off too."""

ROUTER_MEASURED_COSTS_ATTR = "measured_costs"
"""The attribute, on a router function or object, that prices what the price list cannot price before the call (a
browse agent billed per step, say): a mapping of ``(method, backend, mode)`` to US dollars, in the list's own unit
(per call; per page for extract). A cost for a search's default also prices the depths the vendor bills alike
(``same_price_depths``), unless a depth has its own. Used only for that router's calls, and only where the list has
no price: a list price always wins. For per-step billing, give a conservative cost -- a high percentile of the
measured cost per run -- since a mean under-prices long runs and the budget is held to the estimate."""

ROUTER_THREAD_NAME = "web-router-router"
"""The name of the worker thread a sync router runs on, and of the loop thread an async one runs on from sync code."""


MSG_ROUTER_FORM = (
    "router= takes a function, a coroutine function, or an object with route(req) or aroute(req); got {kind}."
)
MSG_ROUTER_CLASS = "router= got the class {name!r}; pass an instance of it."
MSG_ROUTER_TIMEOUT_S = "A router's timeout_s must be a positive number of seconds; got {value!r}."
MSG_ROUTE_TOOLS = "route_tools takes a collection of tool names from {known}; got {got!r}."
MSG_ROUTER_ROUTE_TOOLS = "A router's route_tools attribute takes a collection of tool names from {known}; got {got!r}."
MSG_ROUTE_MODES = "route_modes takes True, False or None; got {got!r}."
MSG_ROUTER_ROUTE_MODES = "A router's route_modes attribute takes True or False; got {got!r}."
MSG_ROUTER_EXTRA_MODES = (
    "A router's extra_modes attribute takes a mapping of search or browse backend to a list of mode ids, "
    "such as {{'parallel': ['parallel-turbo+fast']}}; got {got!r}."
)
MSG_ROUTER_MEASURED_COSTS = (
    "A router's measured_costs attribute takes a mapping of (method, backend, mode) to a cost in US dollars of 0 or "
    "more, such as {{('browse', 'browser-use', None): 0.2}}; got {got!r}."
)
MSG_ROUTER_MEASURED_COSTS_TOO_LONG = "a cost with too many digits to show"
MSG_OPTIMIZE_FOR = "optimize_for takes {known} or None; got {got!r}."

MSG_PREFER = "prefer takes {known} or None; got {got!r}."
MSG_ROUTER_FAILED = (
    "Router {router!r} failed ({code}); fail_on_router_error=True raises rather than use the static order."
)
MSG_ROUTER_OTHER_LOOP = "The router answered with a future bound to another event loop, which this call cannot await."

ROUTER_URL_POLICY_ATTR = "min_url_policy"
"""The attribute a router sets to hold the URLs it sets to a ``url_policy`` when the caller sets none: the
``remote`` router sets ``public_only``, since its answers come over the network."""

ROUTER_NAME_ATTR = "router_name"
"""The attribute, on a router function or object, that names it in a decision record; its qualified name if unset."""

MSG_ROUTER_NAME = "A router's name must be a non-empty string; got {name!r}."
MSG_ROUTER_FACTORY = "register_router({name!r}, ...) takes a callable that builds a router; got {kind}."
MSG_ROUTER_BUILT_NONE = "router={name!r}: its registered factory returned None, not a router."
MSG_ROUTER_UNKNOWN = (
    "router={name!r} names no registered router; register_router() or an installed router plugin adds one. "
    "Known: {known}."
)
MSG_ROUTER_CONFIG_UNNAMED = "router_config= configures a router named by string, router='name'; pass it with one."
MSG_ROUTER_CONFIG_UNKNOWN = "router={name!r} does not take the router_config key(s) {keys}; it takes: {takes}."
MSG_ROUTER_CONFIG_MISSING = "router={name!r} needs the router_config key(s) {keys}."
MSG_ROUTER_NO_BALANCED = (
    "router={name!r} takes no `balanced` goal: its optimize_for takes 'cost', 'speed' or 'quality'."
)
MSG_ROUTER_DISCARD_FAILED = "A router built by name and refused did not close ({kind}); it is dropped."
MSG_TOOLS_SYNC_IN_LOOP = "call() on an AsyncWebRouter blocks its caller; from async code, await acall() instead."
