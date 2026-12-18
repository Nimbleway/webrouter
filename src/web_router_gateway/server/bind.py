"""Refuse a listener that would take plain HTTP from the network.

The Gateway does not terminate TLS itself. A listener on anything but loopback is safe only behind a
proxy that does, and the Gateway knows of one only when ``server.client_ip`` is in forwarded mode,
which names the proxy's addresses.
"""

from __future__ import annotations

import ipaddress

from web_router_gateway.config import GatewayConfig
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.server.constants import MSG_PUBLIC_BIND, MSG_SAME_SOCKET

LOCALHOST = "localhost"


def is_loopback(host: str) -> bool:
    """Whether ``host`` is a loopback address; any other name may resolve to a public one."""
    if host == LOCALHOST:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_binds(config: GatewayConfig) -> None:
    """Raise :class:`GatewayConfigError` for listeners that must not start as configured."""
    server = config.server
    if (server.data.host, server.data.port) == (server.admin.host, server.admin.port):
        raise GatewayConfigError(MSG_SAME_SOCKET.format(host=server.data.host, port=server.data.port))
    if server.client_ip.mode == "forwarded":
        return
    for field, listener in (("server.data", server.data), ("server.admin", server.admin)):
        if not is_loopback(listener.host):
            raise GatewayConfigError(MSG_PUBLIC_BIND.format(field=field, host=listener.host))
