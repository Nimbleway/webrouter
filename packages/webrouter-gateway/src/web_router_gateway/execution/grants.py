"""What one virtual key may do: its methods, its backends, its per-call cap and the credential set it runs on.

:meth:`Grant.admit` is the library's ``admit`` hook, asked again before every attempt, so a key that shares a
pooled router with a wider key never reaches a backend it was not granted.
"""

from __future__ import annotations

import random
from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal

from web_router import InvalidParameterError
from web_router.constants import DELEGATING_PROVIDERS
from web_router.constants_modes import ID_SEP, TOOLS
from web_router.routing import Attempt
from web_router.types import provider_name
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.budgets import estimate_micros
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants_providers import BROWSER_METHOD, PROFILE_AUTO
from web_router_gateway.execution.constants import MSG_AUTO_SPELLED, OPERATIONS, PROVIDER_FIELD
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.providers.keys import Route
from web_router_gateway.providers.profiles import profile_refusal


@dataclass(frozen=True)
class Grant:
    """One key's permissions. ``None`` for ``methods`` or ``providers`` means every one, except browser sessions,
    which ``methods`` has to name."""

    credential_set: str
    methods: frozenset[str] | None = None
    providers: frozenset[str] | None = None
    max_cost_micros: int | None = None
    profile: str = PROFILE_AUTO
    """The routing profile its calls run on: its team's, else auto's own order."""
    routing_refused: bool = False
    """Whether that profile cannot run under gateway.yaml now; a call that names its provider is not routed."""

    def route(self, provider: str | None) -> Route:
        """The router a call leases: a named provider runs on the set alone, a routed call on the profile.

        Raises:
            ExecutionError: ``routing_unavailable`` for a routed call while the profile cannot run.
        """
        if provider is not None and backend(provider) not in DELEGATING_PROVIDERS:
            return Route(self.credential_set)
        if self.routing_refused:
            raise ExecutionError(ExecutionCode.ROUTING_UNAVAILABLE)
        return Route(self.credential_set, profile=self.profile)

    def unrouted(self) -> Grant:
        """This grant with its profile's router left out, for what asks no router: the MCP tool listing, and a browser
        session, which names its vendor.

        Its credential set, methods and vendors still apply. Never for a call a profile may route.
        """
        return replace(self, profile=PROFILE_AUTO, routing_refused=False)

    def allows(self, method: str, provider: str) -> bool:
        """Whether this key may send ``method`` to ``provider``, by the backend it names however it is spelled."""
        return self.allows_method(method) and self.reaches(backend(provider))

    def allows_method(self, method: str) -> bool:
        return method != BROWSER_METHOD if self.methods is None else method in self.methods

    def reaches(self, name: str) -> bool:
        """Whether a call may reach the backend registered as ``name``."""
        return self.providers is None or name in self.providers

    def callable_methods(self, methods: Iterable[str]) -> list[str]:
        """Those of ``methods`` this key may call, in their order."""
        return [method for method in methods if self.allows_method(method)]

    def callable_backends(self) -> frozenset[str] | None:
        """Each backend a call may name, or ``None`` when the grant does not narrow them. An entry spelled otherwise
        than its registry name (``search:exa``) matches no call and is left out, as are ``auto`` and the routers."""
        if self.providers is None:
            return None
        named = frozenset(one for one in self.providers if backend(one) == one and self.reaches(one))
        listed: frozenset[str] = named - DELEGATING_PROVIDERS
        return listed

    def admit(self, attempt: Attempt) -> bool:
        """The ``admit`` hook: refuse every candidate and attempt outside the grant."""
        return self.allows(attempt.tool, attempt.provider)

    def check(self, method: str, provider: str) -> None:
        """Refuse a call this key may not make, before it is priced, held or sent.

        ``max`` races members the per-attempt holds never see, so it is refused whatever the grant.
        """
        if method not in OPERATIONS or not self.allows_method(method):
            raise ExecutionError(ExecutionCode.METHOD_NOT_ALLOWED)
        name = backend(provider)
        if name in DELEGATING_PROVIDERS - {PROFILE_AUTO} or (name != PROFILE_AUTO and not self.allows(method, name)):
            raise ExecutionError(ExecutionCode.VENDOR_NOT_ALLOWED)


def as_sent(method: str, provider: str) -> str:
    """``provider`` as the library is given it: ``auto`` in any case, and ``search:auto`` for a search, as ``auto``.

    The library routes ``search:auto`` and ``auto:fast`` but estimates each as one unpriced backend, so it would be
    held wrongly: a mode on auto, or another method's prefix, is refused before anything is held.

    Raises:
        InvalidParameterError: ``provider`` is auto with a mode or another method's prefix.
    """
    if backend(provider) != PROFILE_AUTO:
        return provider
    if provider_name(provider) not in (PROFILE_AUTO, f"{method}{ID_SEP}{PROFILE_AUTO}"):
        raise InvalidParameterError(PROVIDER_FIELD, MSG_AUTO_SPELLED.format(method=method))
    return PROFILE_AUTO


def backend(provider: str) -> str:
    """The backend a provider argument names, read as the library reads a pinned id (any case, ``[tool:]name[:mode]``).

    ``EXA``, ``exa:exa-instant`` and ``search:exa:exa-instant`` are all ``exa``.
    """
    parts: list[str] = provider_name(provider).split(ID_SEP)
    return parts[1] if len(parts) > 1 and parts[0] in TOOLS else parts[0]


def grant_for(config: GatewayConfig, principal: Principal) -> Grant:
    """The grant gateway.yaml gives ``principal``; an admin key gets none."""
    if principal.plane is not Plane.DATA:
        raise ExecutionError(ExecutionCode.KEY_NOT_ALLOWED)
    rule = config.policy.default
    cap = rule.max_cost_per_call_usd
    team = next((one for one in config.teams if one.id == principal.team), None)
    profile = PROFILE_AUTO if team is None or team.profile is None else team.profile
    return Grant(
        credential_set=_credential_set(config, principal.team),
        methods=None if rule.methods is None else frozenset(rule.methods),
        max_cost_micros=None if cap is None else estimate_micros(Decimal(str(cap))),
        profile=profile,
        routing_refused=profile_refusal(config, profile) is not None,  # the pool checks it again on every lease
    )


def _credential_set(config: GatewayConfig, team_id: str | None) -> str:
    """One set of the team's lane, drawn by weight, else the first set gateway.yaml defines; with none, nothing can run.

    Drawn, not taken in turn: a call asks for its grant more than once, which would skew a turn.
    """
    team = next((one for one in config.teams if one.id == team_id), None)
    lane = None if team is None else next((one for one in config.lanes if one.id == team.lane), None)
    if lane is not None:
        return random.choices(lane.sets, [entry.weight for entry in lane.sets])[0].set
    if not config.credential_sets:
        raise ExecutionError(ExecutionCode.CREDENTIALS_UNAVAILABLE)
    return config.credential_sets[0].id
