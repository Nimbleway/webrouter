"""Build one isolated router from a resolved credential set: no environment, public URLs only, keyless off by default.

The router holds exactly the set's credentials and reads nothing from the process environment. Its ``auto`` is the
library's own order over what the set holds; the keyless tiers of search and extract join it only when gateway.yaml
says ``keyless: true``, and the local browser never does.
"""

from __future__ import annotations

from typing import Any, TypeVar

from web_router import AsyncWebRouter, WebRouter
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants_providers import (
    BROWSER_METHOD,
    KEYLESS_METHODS,
    MSG_PREFERENCE_UNSUPPORTED,
    MSG_ROUTER_UNSUPPORTED,
    MSG_UNKNOWN_LANE,
    MSG_UNKNOWN_PROFILE,
    PROFILE_AUTO,
    URL_POLICY,
)
from web_router_gateway.providers.credentials import ResolvedSet
from web_router_gateway.providers.errors import CredentialError
from web_router_gateway.providers.keys import PoolKey, Route

R = TypeVar("R", WebRouter, AsyncWebRouter)


def keyed_chains(resolved: ResolvedSet, methods: tuple[str, ...]) -> dict[str, list[str]]:
    """``auto``'s own order for each of ``methods`` over the backends ``resolved`` holds, keyless members left out.

    Read from a router that holds ``resolved`` and reads no environment, so a key the Gateway's process happens to
    hold never adds a member. A keyless member that is also held is kept: given its key, it sends it.
    """
    held = resolved.held
    with WebRouter(provider_config=_backends(resolved), use_environment=False) as probe:
        autos = {
            KEYLESS_METHODS[0]: probe.get_provider(PROFILE_AUTO),
            KEYLESS_METHODS[1]: probe.get_extract_provider(PROFILE_AUTO),
            BROWSER_METHOD: probe.get_browser_provider(PROFILE_AUTO),
        }
        return {method: [name for name in getattr(autos[method], "members", ()) if name in held] for method in methods}


def _backends(resolved: ResolvedSet) -> dict[str, dict[str, Any]]:
    return {name: dict(values) for name, values in resolved.backends.items()}


def router_options(resolved: ResolvedSet, *, keyless: bool) -> dict[str, Any]:
    """The constructor arguments of a router that holds ``resolved`` and nothing else."""
    methods = (BROWSER_METHOD,) if keyless else (*KEYLESS_METHODS, BROWSER_METHOD)
    provider_config = _backends(resolved)
    provider_config[PROFILE_AUTO] = {"chain": keyed_chains(resolved, methods)}
    return {
        "provider_config": provider_config,
        "data_api_credentials": {vendor: dict(values) for vendor, values in resolved.data_apis.items()},
        "url_policy": URL_POLICY,
        "use_environment": False,
    }


def check_key(config: GatewayConfig, key: Route) -> None:
    """Refuse a lane or profile gateway.yaml does not define, a router other than auto, or any preference.

    Raises:
        CredentialError: naming what was refused.
    """
    if key.lane is not None and key.lane not in {lane.id for lane in config.lanes}:
        raise CredentialError(MSG_UNKNOWN_LANE.format(lane=key.lane))
    if key.preference is not None:
        raise CredentialError(MSG_PREFERENCE_UNSUPPORTED.format(preference=key.preference))
    if key.profile == PROFILE_AUTO:
        return
    profile = next((p for p in config.routing.profiles if p.id == key.profile), None)
    if profile is None:
        raise CredentialError(MSG_UNKNOWN_PROFILE.format(profile=key.profile))
    if profile.router != PROFILE_AUTO:
        raise CredentialError(MSG_ROUTER_UNSUPPORTED.format(profile=profile.id, router=profile.router))


def build_router(cls: type[R], config: GatewayConfig, key: PoolKey, resolved: ResolvedSet) -> R:
    """A new ``cls`` for ``key``, holding ``resolved``'s credentials only; ``key`` has passed :func:`check_key`."""
    return cls(**router_options(resolved, keyless=config.keyless))
