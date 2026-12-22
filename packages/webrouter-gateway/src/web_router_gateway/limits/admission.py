"""Take a caller's key and team permits before any provider work, and give each back exactly once.

Permits are always taken key first, then team, so two callers never wait on each other in a cycle.
If the team refuses, the key permit already taken goes back before the refusal reaches the caller,
and a refused call never counts toward any rate.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from web_router_gateway.auth import Principal
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_limits import Limit, Limits
from web_router_gateway.limits.local import LocalPermitStore
from web_router_gateway.limits.store import Permit, Scope


class LimitPolicy:
    """Which limits apply to a caller: the default per-key limit, and its team's own or the default."""

    def __init__(self, limits: Limits, teams: Mapping[str, Limit] | None = None) -> None:
        self.limits = limits
        self.teams = dict(teams or {})

    @classmethod
    def from_config(cls, config: GatewayConfig) -> LimitPolicy:
        # A team's limits that set nothing, such as ``{rpm: null}``, keep the team default.
        own = {team.id: team.limits for team in config.teams if team.limits is not None and team.limits != Limit()}
        return cls(config.limits, own)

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
        scopes = self.policy.scopes(principal)
        self.store.check(scopes)  # a call already over any of its rates is refused before it waits
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.wait  # one wait covers the key and the team together
        held: list[Permit] = []
        try:
            for scope, limit in scopes:
                held.append(await self.store.acquire(scope, limit, deadline - loop.time()))
            self.store.start(held)  # every slot is held: the call starts and counts toward its rates
            yield tuple(held)
        finally:  # done, failed, refused or cancelled: every slot taken goes back
            for permit in reversed(held):
                self.store.release(permit)
