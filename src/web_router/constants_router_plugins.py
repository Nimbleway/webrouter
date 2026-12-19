"""Router plugins: routers another package ships, found by entry point and spoken to in the wire format.

Experimental: :mod:`web_router.routing` is new and may change before 1.0.
Kept apart from :mod:`web_router.constants_invoke`, so that file stops growing.
"""

from __future__ import annotations

ROUTER_PLUGIN_GROUP = "webrouter.routers"
"""The entry-point group a package registers its routers under: the entry's name is the router's name, its value
the factory, ``package.module:attribute``."""

PLUGIN_DESCRIBE_VERSION_KEY = "version"
"""``describe()``'s key for the plugin's own version, such as ``0.3.1``; the router carries it as ``version``."""

PLUGIN_DESCRIBE_TIMEOUT_KEY = "timeout_s"
"""``describe()``'s key for the seconds the router may take, as a router's ``timeout_s`` attribute declares them."""

PLUGIN_DESCRIBE_LISTS = ("route_tools", "route_modes", "extra_modes")
"""``describe()``'s keys that are a router's attributes of the same name, as they read in JSON."""

PLUGIN_DESCRIBE_COSTS_KEY = "measured_costs"
"""``describe()``'s key for a router's ``measured_costs``: a list of ``{"method", "provider", "mode", "usd"}``,
since a JSON object cannot be keyed by ``(method, backend, mode)``."""

PLUGIN_COST_FIELDS = ("method", "provider", "mode", "usd")
"""The fields of one ``measured_costs`` entry in ``describe()``: ``mode`` is ``null`` for a backend's default, and
research's effort for a research row."""

MSG_PLUGIN_TWICE = "router={name!r}: two installed packages register it as a router plugin ({dists}); uninstall one."
MSG_PLUGIN_IMPORT = "router={name!r}: the router plugin from {dist} did not import ({kind}: {why})."
PLUGIN_IMPORT_WHY_CHARS = 300
"""How much of an import error's message an import failure quotes."""
MSG_PLUGIN_BUILD = "router={name!r}: the router plugin from {dist} failed to build ({kind})."
MSG_PLUGIN_SHAPE = (
    "router={name!r}: the router plugin from {dist} built {kind}, which has no route(request) and describe() to call."
)
MSG_PLUGIN_DESCRIBE = "router={name!r}: the router plugin from {dist} has a describe() that {why}."
PLUGIN_WHY_RAISED = "raised {kind}"
PLUGIN_WHY_NOT_OBJECT = "answered something other than a JSON object"
PLUGIN_WHY_SCHEMA = 'names no wire schema; it must carry "schema": {expected}'
PLUGIN_WHY_VERSION = "speaks wire schema {got!r}; this web-router speaks schema {expected}, so upgrade one of them"
PLUGIN_WHY_NO_VERSION = "gives no version, a non-empty string such as '0.3.1'"
PLUGIN_WHY_COSTS = (
    "gives a measured_costs that is not a list of objects with method, provider, mode and usd, such as "
    "{'method': 'browse', 'provider': 'browser-use', 'mode': None, 'usd': 0.2}"
)
PLUGIN_WHY_COST_TWICE = "gives measured_costs two rows for {key!r}; give each (method, provider, mode) once"
PLUGIN_WHY_REFUSED = "declares what web-router refuses: {message}"

MSG_PLUGIN_FAILED = "The router plugin {name!r} failed: {why}."
PLUGIN_WHY_ROUTE_RAISED = "route() raised {kind}"
PLUGIN_WHY_UNSERIALIZABLE = "route() answered something that is not plain JSON data"

MSG_CONFORMANCE = "router plugin conformance: {case}: {why}"
CONFORMANCE_WHY_ATTEMPT = "the decision tries {attempt!r}, which the request did not offer"
