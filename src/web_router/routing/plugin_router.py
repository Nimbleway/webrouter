"""``PluginRouter``: a router another package ships, spoken to in the wire format, in process.

Experimental. A plugin never imports web-router: its ``route()`` takes the JSON object the ``remote`` router would
post (:func:`~.wire.request_to_wire`) and answers the JSON object a router service would
(:func:`~.wire.decision_from_wire` reads it), so one router can be shipped as a package and served over HTTP alike.
Its ``describe()`` (:mod:`.plugin_describe`) gives its version and the attributes an in-process router declares,
which this router carries, so ``route_tools``, ``measured_costs`` and the rest reach the call as any router's do.

A ``route()`` that raises, answers what is not plain JSON, or answers no decision of this schema is a router
failure, as a router service's is: ``router_error``, or ``router_invalid`` for an answer that is no decision. The
call runs on the static order, or by its own goal, and ``fail_on_router_error=True`` raises
:class:`~web_router.RouterError` instead.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from web_router.constants_data_driven import DATA_DRIVEN_ROUTER_NAME
from web_router.constants_router_plugins import (
    MSG_PLUGIN_BUILD,
    MSG_PLUGIN_DESCRIBE,
    MSG_PLUGIN_FAILED,
    MSG_PLUGIN_SHAPE,
    PLUGIN_WHY_RAISED,
    PLUGIN_WHY_ROUTE_RAISED,
    PLUGIN_WHY_UNSERIALIZABLE,
)
from web_router.exceptions import ConfigurationError, WebRouterError
from web_router.routing._runner import InvalidAnswer
from web_router.routing.contract import OptimizeFor, Prefer, RouteDecision, RouteRequest
from web_router.routing.goal_names import goal_of
from web_router.routing.plugin_describe import DescribeError, described
from web_router.routing.registry import discard_router
from web_router.routing.route_tools import asked_for, router_goal
from web_router.routing.wire import WireError, WireVersionError, decision_from_wire, request_to_wire
from web_router.types_decision import PREFER_OF


class RouterPluginError(WebRouterError):
    """A router plugin gave no usable decision: recorded as ``router_error``. What it raised is on ``__cause__``."""

    def __init__(self, name: str, why: str) -> None:
        self.name, self.why = name, why
        super().__init__(MSG_PLUGIN_FAILED.format(name=name, why=why))


class RouterPluginInvalid(RouterPluginError, InvalidAnswer):
    """A router plugin answered, but not with a decision of this wire schema: recorded as ``router_invalid``."""


class PluginRouter:
    """A router plugin's object, adapted: wire JSON in and out of its ``route()``, its ``describe()`` as attributes."""

    def __init__(self, name: str, plugin: object, *, dist: str = "", optimize_for: OptimizeFor | None = None) -> None:
        """
        Args:
            name: The router's name, its entry point's.
            plugin: What the plugin's factory built: an object with ``route(request)`` and ``describe()``.
            dist: The package that registered it, for the messages.
            optimize_for: The goal each request is sent with, unless the call has a goal of its own.

        Raises:
            ConfigurationError: for an object without both methods, or a ``describe()`` that raises or answers
                what :func:`~.plugin_describe.described` refuses.
        """
        self.name, self.plugin, self.optimize_for = name, plugin, optimize_for
        self._route = getattr(plugin, "route", None)
        describe = getattr(plugin, "describe", None)
        if not callable(self._route) or not callable(describe):
            raise ConfigurationError(MSG_PLUGIN_SHAPE.format(name=name, dist=dist, kind=type(plugin).__name__))
        try:
            description = described(describe())
        except DescribeError as exc:
            raise ConfigurationError(MSG_PLUGIN_DESCRIBE.format(name=name, dist=dist, why=exc)) from None
        except Exception as exc:  # the plugin's own failure, named by its type
            why = PLUGIN_WHY_RAISED.format(kind=type(exc).__name__)
            raise ConfigurationError(MSG_PLUGIN_DESCRIBE.format(name=name, dist=dist, why=why)) from exc
        self.version = description.version
        self.router_name = name  # the record names the router as a built-in of that name would be named
        self.__dict__.update(description.attributes)  # timeout_s, route_tools, ..., read as any router's

    def __repr__(self) -> str:
        return f"PluginRouter({self.router_name!r})"

    @property
    def prefer(self) -> Prefer | None:
        """The held goal by its older value."""
        return None if self.optimize_for is None else PREFER_OF[self.optimize_for]

    def route(self, req: RouteRequest) -> RouteDecision:
        """Ask the plugin: ``req`` as wire JSON in, its answer read as a router service's is.

        Raises:
            RouterPluginError: for a ``route()`` that raises, or answers a decision of another wire schema.
            RouterPluginInvalid: for an answer that is not plain JSON data or not a decision.
        """
        assert callable(self._route)  # checked when built
        req = asked_for(req, self.optimize_for)
        try:
            # In process: no transport to cap.
            answer = self._route(request_to_wire(req, limit=None))
        except Exception as exc:  # the plugin's own failure, named by its type: its message may quote the prompt
            raise RouterPluginError(self.name, PLUGIN_WHY_ROUTE_RAISED.format(kind=type(exc).__name__)) from exc
        decision = self._decision(answer)
        # A router ranking at balanced has no order of its own to name, so the request's goal is, as remote's is.
        if req.optimize_for == "balanced" and goal_of(decision) is None:
            return replace(decision, optimize_for="balanced")
        return decision

    def _decision(self, answer: Any) -> RouteDecision:
        try:
            plain = json.loads(json.dumps(answer, allow_nan=False))  # what a service could send: no objects, no NaN
        except (TypeError, ValueError, RecursionError):
            raise RouterPluginInvalid(self.name, PLUGIN_WHY_UNSERIALIZABLE) from None
        try:
            return decision_from_wire(plain, limit=None)  # in process, as the request it answers
        except WireError as exc:
            raise RouterPluginInvalid(self.name, str(exc)) from None
        except WireVersionError as exc:  # well formed, of another version: a mismatch, so a router error
            raise RouterPluginError(self.name, str(exc)) from None

    def close(self) -> None:
        """Close the plugin's object: its ``close()``, else its ``aclose()``, when it has either."""
        discard_router(self.plugin)


def plugin_router(name: str, dist: str, factory: Any, config: Mapping[str, Any]) -> PluginRouter:
    """``factory(**config)``, adapted; a failure to build is a configuration error naming the plugin.

    ``data-driven`` ranks by the goal it was built with before a request's, so its own is held here and sent
    with each request instead: a call's goal then wins. Its factory is given neither ``optimize_for`` nor
    ``prefer``. ``balanced`` is held too: it keeps the default order, and the record names it.

    Raises:
        ConfigurationError: for an unknown goal of ``data-driven``, a factory that raises, or one that builds
            what :class:`PluginRouter` refuses.
    """
    options, goal = dict(config), None
    if name == DATA_DRIVEN_ROUTER_NAME:
        goal = router_goal(options.pop("prefer", None), options.pop("optimize_for", None))
    try:
        built = factory(**options)
    except Exception as exc:  # named by its type alone, unchained: its message may echo a router_config value
        raise ConfigurationError(MSG_PLUGIN_BUILD.format(name=name, dist=dist, kind=type(exc).__name__)) from None
    return PluginRouter(name, built, dist=dist, optimize_for=goal)
