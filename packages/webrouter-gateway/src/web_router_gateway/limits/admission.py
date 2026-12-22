"""Take a caller's key and team permits before any provider work, and give each back exactly once.

Permits are always taken key first, then team, so two callers never wait on each other in a cycle.
If the team refuses, the key permit already taken goes back before the refusal reaches the caller.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager

from web_router_gateway.auth import Principal
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_limits import Limit, Limits
from web_router_gateway.limits.local import LocalPermitStore
from web_router_gateway.limits.store import Permit, Scope

log = logging.getLogger(__name__)


class LimitPolicy:
    """Which limits apply to a caller: the default per-key limit, and its team's own or the default."""

    def __init__(self, limits: Limits, teams: Mapping[str, Limit] | None = None) -> None:
        self.limits = limits
        self.teams = dict(teams or {})

    @classmethod
    def from_config(cls, config: GatewayConfig) -> LimitPolicy:
        return cls(config.limits, {team.id: team.limits for team in config.teams if team.limits})

    def scopes(self, principal: Principal) -> list[tuple[Scope, Limit]]:
        found = [(Scope("key", principal.kid), self.limits.key)]
        if principal.team is not None:
            found.append((Scope("team", principal.team), self.teams.get(principal.team, self.limits.team)))
        return [(scope, limit) for scope, limit in found if limit.max_concurrency is not None or limit.rpm is not None]


class Admission:
    def __init__(self, store: LocalPermitStore, policy: LimitPolicy, *, wait: float = 0.0) -> None:
        self.store = store
        self.policy = policy
        self.wait = wait

    @classmethod
    def from_config(cls, config: GatewayConfig) -> Admission:
        return cls(LocalPermitStore(), LimitPolicy.from_config(config), wait=config.limits.wait_seconds)

    @asynccontextmanager
    async def admit(self, principal: Principal) -> AsyncIterator[tuple[Permit, ...]]:
        """Hold the caller's permits for the body of the ``async with``.

        Raises:
            LimitError: a limit refused the call; no permit is held and no provider was called.
        """
        held: list[Permit] = []
        try:
            for scope, limit in self.policy.scopes(principal):
                held.append(await self.store.acquire(scope, limit, self.wait))
            for permit in held:  # a permit granted before a later wait counts from the call's start
                permit.start()
        except BaseException:  # refused or cancelled: the call never started, so its rate is refunded too
            await _release(held, refund=True)
            raise
        try:
            yield tuple(held)
        finally:
            await _release(held)


async def _release(permits: Sequence[Permit], *, refund: bool = False) -> None:
    """Give back every permit, newest first, even when one of them fails to go back."""
    failure: BaseException | None = None
    for permit in reversed(permits):
        try:
            await (permit.refund() if refund else permit.release())
        except BaseException as exc:  # the rest still go back; the first failure is raised, the others logged
            if failure is None:
                failure = exc
            else:
                log.warning("a %s permit did not go back: %r", permit.scope.kind, exc, exc_info=exc)
    if failure is not None:
        raise failure
