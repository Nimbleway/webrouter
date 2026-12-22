"""The data listener's REST plane for ``up``: a router pool, a claim store and the app over them.

:func:`open_data_plane` runs before any socket is bound, so a proxy, CA or credential gateway.yaml cannot use stops
the command before anything listens. The app resolves each client's address before key authentication, so a key
restricted to address ranges is checked against the real client behind a trusted proxy.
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
from web_router_gateway.server.master_key import read_master_key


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
    return DataPlane(config, gateway_pool(config, closer=closer), closer, ClaimStore(engine, digester))


def request_digester(config: GatewayConfig) -> RequestDigester:
    return RequestDigester((read_master_key(config),))
