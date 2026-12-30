"""Build one isolated router from a resolved credential set: no environment, public URLs only, keyless off by default.

The router holds exactly the set's credentials and reads nothing from the process environment. Its ``auto`` is the
library's own order over what the set holds; the keyless tiers of search and extract join it only when gateway.yaml
says ``keyless: true``, and the local browser never does. With keyless off, a call that names a backend the set does
not hold is refused before anything is sent.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any, TypeVar

from web_router import AsyncWebRouter, ConfigurationError, Provider, WebRouter
from web_router.constants import DELEGATING_PROVIDERS
from web_router.constants_modes import ID_SEP, TOOLS
from web_router.routing.remote_config import visible_ascii
from web_router.types import provider_name
from web_router_gateway.config.routers import router_arguments
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants_providers import (
    BACKEND_LOOKUPS,
    BROWSER_METHOD,
    KEYLESS_METHODS,
    MSG_BACKEND_NOT_HELD,
    MSG_PROFILE_SECRET_MALFORMED,
    MSG_PROFILE_SECRET_MISSING,
    MSG_UNKNOWN_LANE,
    PROFILE_AUTO,
    URL_POLICY,
)
from web_router_gateway.providers.credentials import ResolvedSet
from web_router_gateway.providers.errors import CredentialError, ProfileSecretError
from web_router_gateway.providers.keys import Route
from web_router_gateway.providers.profiles import profile_refusal

R = TypeVar("R", WebRouter, AsyncWebRouter)


def keyed_chains(resolved: ResolvedSet, methods: tuple[str, ...]) -> dict[str, list[str]]:
    """``auto``'s own order for each of ``methods`` over the backends ``resolved`` holds, keyless members left out.

    Read from a router that holds ``resolved`` and reads no environment, so a key the Gateway's process happens to
    hold never adds a member. A keyless member that is also held is kept: given its key, it sends it.
    """
    held = resolved.held
    backends = {name: dict(values) for name, values in resolved.backends.items()}
    with WebRouter(provider_config=backends, use_environment=False) as probe:
        autos = {
            KEYLESS_METHODS[0]: probe.get_provider(PROFILE_AUTO),
            KEYLESS_METHODS[1]: probe.get_extract_provider(PROFILE_AUTO),
            BROWSER_METHOD: probe.get_browser_provider(PROFILE_AUTO),
        }
        return {method: [name for name in getattr(autos[method], "members", ()) if name in held] for method in methods}


def router_options(resolved: ResolvedSet, *, keyless: bool) -> dict[str, Any]:
    """The constructor arguments of a router that holds ``resolved`` and nothing else."""
    methods = (BROWSER_METHOD,) if keyless else (*KEYLESS_METHODS, BROWSER_METHOD)
    provider_config: dict[str, Any] = {name: dict(values) for name, values in resolved.backends.items()}
    provider_config[PROFILE_AUTO] = {"chain": keyed_chains(resolved, methods)}
    return {
        "provider_config": provider_config,
        "data_api_credentials": {vendor: dict(values) for vendor, values in resolved.data_apis.items()},
        "url_policy": URL_POLICY,
        "use_environment": False,
    }


def check_key(config: GatewayConfig, key: Route) -> None:
    """Refuse a lane gateway.yaml does not define, or a routing profile that cannot run under it.

    Raises:
        CredentialError: saying what kind of value was refused, never the value.
    """
    if key.lane is not None and key.lane not in {lane.id for lane in config.lanes}:
        raise CredentialError(MSG_UNKNOWN_LANE)
    refusal = profile_refusal(config, key.profile)
    if refusal is not None:
        raise CredentialError(refusal)


def build_router(cls: type[R], config: GatewayConfig, resolved: ResolvedSet, profile_id: str = PROFILE_AUTO) -> R:
    """A new ``cls`` holding ``resolved``'s credentials only, routed as the profile says.

    Raises:
        ProfileSecretError: when the profile's decider key could not be read, or its router refuses its form.
    """
    profile = next((one for one in config.routing.profiles if one.id == profile_id), None)
    secret = resolved.routing.get(profile_id)
    if profile is not None and profile.secret is not None and secret is None:
        raise ProfileSecretError(MSG_PROFILE_SECRET_MISSING, profile_id)
    hop_timeout = config.timeouts.vendor_seconds.model_dump()
    options = router_options(resolved, keyless=config.keyless)
    routed = {} if profile is None else router_arguments(profile.router, profile.options, secret)
    try:
        router = cls(**options, **routed, hop_timeout=hop_timeout)
    except (ConfigurationError, ValueError, TypeError):  # as at load: a registered router may raise any of them
        if secret is None or visible_ascii(secret):  # the rule every built-in decider holds its key to
            raise
        raise ProfileSecretError(MSG_PROFILE_SECRET_MALFORMED, profile_id) from None
    if not config.keyless:
        for lookup in BACKEND_LOOKUPS:
            setattr(router, lookup, functools.partial(_held_only, getattr(router, lookup), resolved.held))
    return router


def _held_only(lookup: Callable[[Any], Any], held: frozenset[str], name: Any = None) -> Any:
    """``lookup(name)``, refusing a backend ``held`` lacks and any provider built elsewhere.

    ``auto`` and ``max`` route on, over the set's own backends.
    """
    if name is None:
        return lookup(name)
    if not isinstance(name, str | Provider):  # a provider instance carries credentials from outside the set
        raise ConfigurationError(MSG_BACKEND_NOT_HELD)
    parts = provider_name(name).split(ID_SEP)  # a pinned id, ``search:exa:exa-instant``, names backend ``exa``
    backend = parts[1] if len(parts) > 1 and parts[0] in TOOLS else parts[0]
    if backend not in held and backend not in DELEGATING_PROVIDERS:
        raise ConfigurationError(MSG_BACKEND_NOT_HELD)
    return lookup(name)
