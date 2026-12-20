"""What one virtual key may do: its methods, its backends, its per-call cap and the credential set it runs on.

A :class:`Grant` is checked twice. :meth:`Grant.check` turns a call away before anything is priced or held: a
method or a named backend outside the grant is refused with 403. :meth:`Grant.admit` is the library's ``admit``
hook, asked about every candidate before ranking and again before every attempt, fallbacks a router appended
included, so a key that shares a pooled router with a wider key still never reaches a backend it was not granted.

:func:`grant_for` builds a key's grant from gateway.yaml: the default policy's methods and cap, and the first
credential set of its team's lane, else the first set gateway.yaml defines. Grants stored per key come later.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from web_router.routing import Attempt
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.budgets import estimate_micros
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants_providers import PROFILE_AUTO
from web_router_gateway.execution.constants import OPERATIONS
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError


@dataclass(frozen=True)
class Grant:
    """One key's permissions. ``None`` for ``methods`` or ``providers`` means every one."""

    credential_set: str
    methods: frozenset[str] | None = None
    providers: frozenset[str] | None = None
    max_cost_micros: int | None = None

    def allows(self, method: str, provider: str) -> bool:
        """Whether this key may send ``method`` to ``provider``."""
        method_ok = self.methods is None or method in self.methods
        return method_ok and (self.providers is None or provider in self.providers)

    def admit(self, attempt: Attempt) -> bool:
        """The ``admit`` hook: refuse every candidate and attempt outside the grant."""
        return self.allows(attempt.tool, attempt.provider)

    def check(self, method: str, provider: str) -> None:
        """Refuse a call this key may not make, before it is priced, held or sent."""
        if method not in OPERATIONS or (self.methods is not None and method not in self.methods):
            raise ExecutionError(ExecutionCode.METHOD_NOT_ALLOWED)
        if provider != PROFILE_AUTO and not self.allows(method, provider):
            raise ExecutionError(ExecutionCode.VENDOR_NOT_ALLOWED)


def grant_for(config: GatewayConfig, principal: Principal) -> Grant:
    """The grant gateway.yaml gives ``principal``; an admin key gets none."""
    if principal.plane is not Plane.DATA:
        raise ExecutionError(ExecutionCode.KEY_NOT_ALLOWED)
    rule = config.policy.default
    cap = rule.max_cost_per_call_usd
    return Grant(
        credential_set=_credential_set(config, principal.team),
        methods=None if rule.methods is None else frozenset(rule.methods),
        max_cost_micros=None if cap is None else estimate_micros(Decimal(str(cap))),
    )


def _credential_set(config: GatewayConfig, team_id: str | None) -> str:
    """The first set of the team's lane, else the first set gateway.yaml defines; with none, nothing can run."""
    team = next((one for one in config.teams if one.id == team_id), None)
    lane = None if team is None else next((one for one in config.lanes if one.id == team.lane), None)
    if lane is not None:
        return lane.sets[0].set
    if not config.credential_sets:
        raise ExecutionError(ExecutionCode.CREDENTIALS_UNAVAILABLE)
    return config.credential_sets[0].id
