"""What each MCP tool offers a key: the options, and the values of each, that a vendor it may use would run now.

An option is offered when a sample call with it set prices on the key's own router, by the check that prices a real
call (:class:`~web_router_gateway.execution.fit.Fit`). So a vendor key, a price, a grant or a cap that changes also
changes the tools, and no list here says what a vendor supports. The router picks the vendor, so none can be named.
"""

from __future__ import annotations

from typing import Any

from mcp.types import Tool

from web_router import AsyncWebRouter
from web_router.exceptions import ConfigurationError
from web_router_gateway.api import constants as c
from web_router_gateway.api.bodies import body_model
from web_router_gateway.api.constants import INCLUDE_RAW_FIELD, PROFILE_FIELD, PROVIDER_FIELD, UNSUPPORTED_FIELDS
from web_router_gateway.constants_providers import PROFILE_AUTO
from web_router_gateway.execution import Call, Grant
from web_router_gateway.execution.fit import Fit, Refusal
from web_router_gateway.execution.hold import Hold
from web_router_gateway.mcp import constants as m

NEVER_OFFERED = UNSUPPORTED_FIELDS | {PROVIDER_FIELD, INCLUDE_RAW_FIELD, PROFILE_FIELD}
SAMPLES: dict[str, Any] = {
    "query": "web",
    "urls": ["https://example.com/"],
    "max_results": 5,
    "include_domains": ["example.com"],
    "exclude_domains": ["example.com"],
    "country": "US",
    "locale": "en",
}
"""An ordinary value of each field that lists none of its own, to ask whether a vendor takes the field."""


def tool_of(method: str, grant: Grant | None = None) -> Tool:
    """``method``'s tool with every option an agent may ever set: what a key is shown when no router can be asked."""
    schema = body_model(method).model_json_schema()
    properties: dict[str, dict[str, Any]] = schema["properties"]
    for name in NEVER_OFFERED.intersection(properties):
        del properties[name]
    for name, description in m.OPTION_DESCRIPTIONS.items():
        if name in properties:
            properties[name]["description"] = description
    if grant is not None:
        _add_profiles(properties, grant)
    return Tool(name=method, description=m.DESCRIPTIONS[method], input_schema=schema)


def offered(router: AsyncWebRouter, grant: Grant, unpriced: str, method: str) -> Tool:
    """``method``'s tool with only the options and values that a call by this key could run with on ``router``."""
    tool = tool_of(method)
    schema = tool.input_schema
    needed = {name: SAMPLES[name] for name in schema["required"]}

    def priced(**options: Any) -> Hold | Refusal:
        fit = Fit(router, Call(method, {**needed, **options}, PROFILE_AUTO), grant, unpriced)
        return fit.priced(fit.options)

    for name in set(schema["properties"]) - set(needed):
        choices = _choices(schema["properties"][name])
        if choices is not None:
            choices[:] = [value for value in choices if isinstance(priced(**{name: value}), Hold)]
        if not (choices if choices is not None else isinstance(priced(**{name: SAMPLES[name]}), Hold)):
            del schema["properties"][name]
    _add_profiles(schema["properties"], grant)
    bare = priced()
    if not isinstance(bare, Hold) and set(schema["properties"]) == set(needed):  # an option left can still run
        why = c.MSG_NO_VENDOR.format(method=method) if isinstance(bare, ConfigurationError) else bare.message
        tool.description = f"{tool.description} Not available now: {why}."
    return tool


def _add_profiles(properties: dict[str, dict[str, Any]], grant: Grant) -> None:
    """Offer ``routing_profile`` to a key that may name more than one profile, with those that can run now."""
    runnable = sorted({grant.profile, *grant.allowed} - grant.unrunnable)
    if grant.allowed - {grant.profile} and runnable:
        properties[PROFILE_FIELD] = {"type": "string", "enum": runnable, "description": m.PROFILE_DESCRIPTION}


def _choices(field: dict[str, Any]) -> list[Any] | None:
    """The list of values ``field``'s schema allows, or ``None`` when it takes any of its type."""
    return next((one["enum"] for one in field["anyOf"] if "enum" in one), None)
