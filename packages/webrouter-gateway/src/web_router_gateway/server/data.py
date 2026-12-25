"""The data listener's REST plane for ``up``: a router pool, a claim store and the app over them.

:func:`open_data_plane` runs before any socket is bound, so a proxy or CA the routers cannot use, or stored
credentials the master key cannot open, stops the command before anything listens. A set's ``env:`` secret is read
only when a call leases the set, so an unset one fails each call that leases that set, not the command; ``up`` names
each unset one on stderr as it starts, so the operator learns of it before the first call fails. The app
resolves each client's address before key authentication, so a key restricted to address ranges is checked against the
real client behind a trusted proxy.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine

from web_router import AsyncWebRouter
from web_router_gateway.api import build_data_app
from web_router_gateway.auth import KeyCache
from web_router_gateway.auth.middleware import App
from web_router_gateway.browser import Browsers
from web_router_gateway.config import GatewayConfig
from web_router_gateway.constants import PROG, REF_ENV
from web_router_gateway.execution import Executor
from web_router_gateway.providers import LoopCloser, RouterPool, gateway_pool
from web_router_gateway.requests import ClaimStore, RequestDigester
from web_router_gateway.secrets import master_key
from web_router_gateway.server.constants import MSG_UNSET_VARIABLE


@dataclass(frozen=True)
class DataPlane:
    config: GatewayConfig
    pool: RouterPool[AsyncWebRouter, Any]
    closer: LoopCloser
    claims: ClaimStore
    browsers: Browsers | None = None

    def app(self, cache: KeyCache) -> App:
        return build_data_app(self.config, self.pool, self.claims.engine, self.claims, cache, browsers=self.browsers)

    async def aclose(self) -> None:
        """End every browser session, retire every router, then wait for the routers' clients to close on this loop.

        Call it before the loop ends and the store closes: ending a session settles it.
        """
        if self.browsers is not None:
            await self.browsers.aclose()
        self.pool.close()
        await self.closer.wait()


def open_data_plane(config: GatewayConfig, engine: Engine, digester: RequestDigester) -> DataPlane:
    warn_unset_variables(config)
    closer = LoopCloser()
    pool, claims = gateway_pool(config, closer=closer, engine=engine), ClaimStore(engine, digester)
    browsers = Browsers(config, Executor(config, pool, engine, claims), engine) if config.browser.enabled else None
    return DataPlane(config, pool, closer, claims, browsers)


def request_digester(config: GatewayConfig) -> RequestDigester:
    return RequestDigester((master_key.read(config),))


def warn_unset_variables(config: GatewayConfig) -> None:
    """Print one stderr line per unset or blank ``env:`` variable, naming it and its credential, never a value."""
    references = {
        (credential.id, reference.removeprefix(REF_ENV))
        for credential in config.credentials
        for reference in credential.values.values()
        if reference.startswith(REF_ENV)
    }
    for credential, name in sorted(references):
        if not os.environ.get(name, "").strip():
            print(f"{PROG}: {MSG_UNSET_VARIABLE.format(name=name, credential=credential)}", file=sys.stderr, flush=True)
