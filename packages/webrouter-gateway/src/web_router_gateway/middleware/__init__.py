"""Transport middleware shared by the Gateway's REST and MCP apps: client addresses, then keys.

:func:`web_router_gateway.middleware.asgi.guard` wraps an ASGI app in both layers, so a key
restricted to address ranges is refused with 403 before the app, and so any paid planning or
provider call, ever runs. This package root imports only the resolver, which the key check uses.
"""

from __future__ import annotations

from web_router_gateway.middleware.client_ip import ClientAddress, ClientIpResolver, Unresolved

__all__ = ["ClientAddress", "ClientIpResolver", "Unresolved"]
