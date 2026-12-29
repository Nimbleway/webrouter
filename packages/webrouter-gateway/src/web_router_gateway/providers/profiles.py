"""Whether a routing profile may run now: asked before every lease, as the switch may change.

Its shape -- one key, for one network decider, priced -- is checked once, when gateway.yaml loads.
"""

from __future__ import annotations

from web_router_gateway.config.routers import is_local, members
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants_providers import MSG_EXTERNAL_ROUTERS_OFF, MSG_UNKNOWN_PROFILE, PROFILE_AUTO


def profile_refusal(config: GatewayConfig, profile_id: str) -> str | None:
    """Why the profile cannot run under ``config``, or ``None`` when it can."""
    if profile_id == PROFILE_AUTO:
        return None
    profile = next((one for one in config.routing.profiles if one.id == profile_id), None)
    if profile is None:
        return MSG_UNKNOWN_PROFILE
    names = [name for name, _ in members(profile.router, profile.options)]
    if not config.routing.external_routers and not all(map(is_local, names)):
        return MSG_EXTERNAL_ROUTERS_OFF
    return None
