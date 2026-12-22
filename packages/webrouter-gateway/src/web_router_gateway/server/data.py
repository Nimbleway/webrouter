"""The data listener's REST plane for ``up``: a router pool, a claim store and the app over them.

:func:`open_data_plane` runs before any socket is bound, so a proxy or CA the routers cannot use, or stored
credentials the master key cannot open, stops the command before anything listens. A set's ``env:`` secret is read
only when a call leases the set, so an unset one fails each call that leases that set, not the command. The app
resolves each client's address before key authentication, so a key restricted to address ranges is checked against the
real client behind a trusted proxy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine

from web_router import AsyncWebRouter
from web_router_gateway.api import build_data_app
from web_router_gateway.auth import KeyCache
from web_router_gateway.auth.middleware import App
from web_router_gateway.config import GatewayConfig
from web_router_gateway.providers import RouterPool, gateway_pool
from web_router_gateway.providers.factory import LoopCloser
from web_router_gateway.requests import ClaimStore, RequestDigester
from web_router_gateway.secrets import master_key


@dataclass(frozen=True)
class DataPlane:
    config: GatewayConfig
    pool: RouterPool[AsyncWebRouter, Any]
    closer: LoopCloser
    claims: ClaimStore

    def app(self, cache: KeyCache) -> App:
        return build_data_app(self.config, self.pool, self.claims.engine, self.claims, cache)

    async def aclose(self) -> None:
        """Retire every router, then wait for their clients to close on this loop: call it before the loop ends."""
        self.pool.close()
        await self.closer.wait()


def open_data_plane(config: GatewayConfig, engine: Engine, digester: RequestDigester) -> DataPlane:
    closer = LoopCloser()
    return DataPlane(config, gateway_pool(config, closer=closer, engine=engine), closer, ClaimStore(engine, digester))


def request_digester(config: GatewayConfig) -> RequestDigester:
    return RequestDigester((master_key.read(config),))
