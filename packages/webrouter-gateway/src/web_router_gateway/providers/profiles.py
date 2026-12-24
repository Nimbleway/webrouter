"""Routing profiles: which routers stay on this machine, and what a profile's router is built with.

Local routers -- rules, cheapest first, preferred and the data-driven plugin -- decide without the network. Every
other router, an installed plugin the Gateway does not know included, is taken to ask a decider over the network:
it runs only when gateway.yaml sets ``routing.external_deciders``, and a fallback runs only when every member may.
The built-in network deciders take their key as ``api_key``, given from the profile's secret, never from the
environment.
"""

from __future__ import annotations

import copy
from typing import Any

from pydantic import JsonValue

from web_router.constants_data_driven import DATA_DRIVEN_ROUTER_NAME
from web_router.constants_decider import LLM_ROUTER_NAME, SYSTEMONE_ROUTER_NAME
from web_router.constants_decider_gemini import GEMINI_ROUTER_NAME
from web_router.constants_fallback import FALLBACK_ROUTER_NAME
from web_router.constants_prefer import PREFERRED_ROUTER_NAME
from web_router.constants_remote import REMOTE_ROUTER_NAME
from web_router.constants_routing import CHEAPEST_ROUTER_NAME, RULES_ROUTER_NAME
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_policy import RoutingProfile
from web_router_gateway.constants_providers import (
    MSG_DECIDERS_OFF,
    MSG_PROFILE_NESTED,
    MSG_PROFILE_NO_SECRET,
    MSG_PROFILE_TWO_KEYED,
    MSG_UNKNOWN_PROFILE,
    PROFILE_AUTO,
)

LOCAL_ROUTERS = frozenset({PROFILE_AUTO, RULES_ROUTER_NAME, CHEAPEST_ROUTER_NAME, PREFERRED_ROUTER_NAME})
LOCAL_ROUTERS |= {DATA_DRIVEN_ROUTER_NAME}
KEYED_ROUTERS = frozenset({REMOTE_ROUTER_NAME, LLM_ROUTER_NAME, SYSTEMONE_ROUTER_NAME, GEMINI_ROUTER_NAME})
_UNREADABLE: str = REMOTE_ROUTER_NAME  # a member the Gateway cannot read is treated as a network decider
_NAME = "name"
_MEMBERS = "routers"
_KEY = "api_key"


def profile_refusal(config: GatewayConfig, profile_id: str) -> str | None:
    """Why the profile cannot run under ``config``, or ``None`` when it can: asked before every lease."""
    if profile_id == PROFILE_AUTO:
        return None
    profile = next((one for one in config.routing.profiles if one.id == profile_id), None)
    if profile is None:
        return MSG_UNKNOWN_PROFILE
    members = _member_list(profile.router, profile.options)
    if FALLBACK_ROUTER_NAME in members:
        return MSG_PROFILE_NESTED
    if not config.routing.external_deciders and not set(members) <= LOCAL_ROUTERS:
        return MSG_DECIDERS_OFF
    keyed = [name for name in members if name in KEYED_ROUTERS]
    if len(keyed) > 1:
        return MSG_PROFILE_TWO_KEYED
    if keyed and profile.secret is None:
        return MSG_PROFILE_NO_SECRET
    return None


def router_arguments(profile: RoutingProfile | None, secret: str | None) -> dict[str, Any]:
    """``router`` and ``router_config`` for a router on ``profile``; nothing for auto's own order."""
    if profile is None or profile.router == PROFILE_AUTO:
        return {}
    options: dict[str, Any] = copy.deepcopy(profile.options)
    if profile.router in KEYED_ROUTERS:
        options[_KEY] = secret
    elif profile.router == FALLBACK_ROUTER_NAME and isinstance(options.get(_MEMBERS), list):
        options[_MEMBERS] = [_keyed_member(member, secret) for member in options[_MEMBERS]]
    return {"router": profile.router, "router_config": options}


def _keyed_member(member: Any, secret: str | None) -> Any:
    """A fallback member, given the key when it is a network decider that takes one."""
    if isinstance(member, str) and member in KEYED_ROUTERS:
        return {_NAME: member, _KEY: secret}
    if isinstance(member, dict) and member.get(_NAME) in KEYED_ROUTERS:
        return {**member, _KEY: secret}
    return member


def _member_list(router: str, options: dict[str, JsonValue]) -> list[str]:
    """The router's own name, or a fallback's members' names; a member the Gateway cannot read counts as remote."""
    if router != FALLBACK_ROUTER_NAME:
        return [router]
    members = options.get(_MEMBERS)
    if not isinstance(members, list):
        return [_UNREADABLE]
    return [_member_name(member) for member in members]


def _member_name(member: JsonValue) -> str:
    if isinstance(member, str):
        return member
    if isinstance(member, dict) and isinstance(member.get(_NAME), str):
        return str(member[_NAME])
    return _UNREADABLE
