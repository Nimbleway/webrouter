"""Vendor credentials and the pool of isolated routers the Gateway's calls run on.

:class:`CredentialResolver` reads a credential set from the references gateway.yaml registers, and
:func:`gateway_pool` leases one router per set version, lane and routing profile, each reading
nothing from the process environment.
"""

from __future__ import annotations

from web_router_gateway.providers.credentials import CredentialResolver, ResolvedSet
from web_router_gateway.providers.errors import CredentialError, PoolClosedError, PoolFullError, ProfileSecretError
from web_router_gateway.providers.factory import LoopCloser, gateway_pool
from web_router_gateway.providers.keys import PoolKey, Route
from web_router_gateway.providers.pool import RouterPool

__all__ = [
    "CredentialError",
    "CredentialResolver",
    "LoopCloser",
    "PoolClosedError",
    "PoolFullError",
    "PoolKey",
    "ProfileSecretError",
    "ResolvedSet",
    "Route",
    "RouterPool",
    "gateway_pool",
]
