"""The ASGI layers every Gateway transport shares, so REST and MCP resolve and check clients alike.

:class:`ClientIpMiddleware` must be the outermost layer: it reads ``scope["client"]``, the socket
peer, before anything can rewrite it, and leaves its :class:`ClientAddress` in
``scope["state"]["client_ip"]``. Run the server with :data:`UVICORN_OPTIONS`: uvicorn's own
proxy-header handling is on by default and would hand over a header's claim as the socket peer.
"""

from __future__ import annotations

from web_router_gateway.auth.authenticate import Authenticator
from web_router_gateway.auth.middleware import CLIENT_IP_STATE, App, KeyAuthMiddleware, Receive, Scope, Send
from web_router_gateway.config.schema_server import ClientIp
from web_router_gateway.middleware.client_ip import ClientIpResolver

# Pass to every uvicorn.Config that serves a guarded app; only ClientIpMiddleware reads forwarding headers.
UVICORN_OPTIONS = {"proxy_headers": False}


class ClientIpMiddleware:
    def __init__(self, app: App, resolver: ClientIpResolver) -> None:
        self.app = app
        self.resolver = resolver

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        peer = str(client[0]) if client else None
        state = dict(scope.get("state") or {})
        state[CLIENT_IP_STATE] = self.resolver.resolve(peer, scope.get("headers", ()))
        await self.app({**scope, "state": state}, receive, send)


def guard(app: App, authenticator: Authenticator, client_ip: ClientIp) -> App:
    """Wrap a transport's app: resolve the client, then authenticate and check the key's ranges."""
    return ClientIpMiddleware(KeyAuthMiddleware(app, authenticator), ClientIpResolver(client_ip))
