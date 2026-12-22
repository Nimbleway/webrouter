"""Which backends a REST call may reach: those its credential set holds, keyless ones only when enabled, never local.

A pooled router already leaves the keyless tiers out of ``auto`` unless gateway.yaml says ``keyless: true``, but a
call may still name a backend, and extract's ``auto`` reads document URLs through a parser that fetches them from
the Gateway's own host. :class:`ServedGrant` closes both: its ``admit`` hook refuses, before ranking and before every
attempt, any backend the credential set does not hold (unless keyless is on) and every local-fetch backend, and a
call naming such a backend is refused with 422 ``no_backend_configured`` before anything is priced.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass

from web_router.registry import available_extract_providers, available_providers
from web_router.registry_answer import available_answer_providers
from web_router_gateway.api import constants as c
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants_providers import PROFILE_AUTO
from web_router_gateway.execution import Grant, Grants
from web_router_gateway.execution.grants import backend

KNOWN: dict[str, Callable[[], list[str]]] = {
    "search": available_providers,
    "extract": available_extract_providers,
    "answer": available_answer_providers,
}
"""Each served method's backends by name, built-in and custom alike: a name outside them is no backend at all."""

Held = Callable[[str], frozenset[str]]
"""The backends a credential set holds a credential for, by set ID."""


@dataclass(frozen=True)
class ServedGrant(Grant):
    """A grant narrowed to the backends this transport may reach. ``served`` ``None`` means any keyless one too."""

    served: frozenset[str] | None = None
    refused: frozenset[str] = c.LOCAL_FETCH_BACKENDS

    def reachable(self, provider: str) -> bool:
        name = backend(provider)
        return name not in self.refused and (self.served is None or name in self.served)

    def allows(self, method: str, provider: str) -> bool:
        return self.reachable(provider) and super().allows(method, provider)

    def check(self, method: str, provider: str) -> None:
        """The grant's own check first (403), then 422 for a named backend this Gateway does not serve."""
        Grant.check(dataclasses.replace(self, served=None, refused=frozenset()), method, provider)
        name = backend(provider)
        if name != PROFILE_AUTO and not (self.reachable(name) and name in KNOWN[method]()):
            raise ApiError(ApiCode.NO_BACKEND_CONFIGURED, c.MSG_NO_BACKEND)


def held_backends(config: GatewayConfig) -> Held:
    """Each credential set's backends, read from gateway.yaml: the vendor of every credential it lists."""
    vendors = {credential.id: credential.vendor for credential in config.credentials}
    sets = {one.id: frozenset(vendors[m] for m in one.members if m in vendors) for one in config.credential_sets}
    return lambda set_id: sets.get(set_id, frozenset())


def serving(grants: Grants, config: GatewayConfig, held: Held | None = None) -> Grants:
    """``grants`` narrowed by :class:`ServedGrant`: held backends only unless ``keyless`` is on, never local fetch."""
    holds = held or held_backends(config)

    def grant(principal: Principal) -> Grant:
        base = grants(principal)
        values = {field.name: getattr(base, field.name) for field in dataclasses.fields(Grant)}
        served = None if config.keyless else holds(base.credential_set)
        return ServedGrant(**values, served=served)

    return grant
