"""Refuse a listener that would take plain HTTP from the network.

The Gateway does not terminate TLS itself. A listener on anything but loopback is safe only behind a
proxy that does, and the Gateway knows of one only when ``server.client_ip`` is in forwarded mode,
which names the proxy's addresses. That proxy fronts the data listener only: the admin listener
stays on loopback in every mode.
"""

from __future__ import annotations

import ipaddress

from web_router_gateway.config import GatewayConfig
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.server.constants import MSG_ADMIN_BIND, MSG_PUBLIC_BIND, MSG_SAME_SOCKET

LOCALHOST = "localhost"


def is_loopback(host: str) -> bool:
    """Whether ``host`` is a loopback address; any other name may resolve to a public one."""
    if host == LOCALHOST:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _unspecified(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_unspecified
    except ValueError:
        return False


def _same_socket(first: str, second: str) -> bool:
    """Whether two hosts on one port collide: the same host, or a wildcard that covers the other."""
    return first == second or _unspecified(first) or _unspecified(second)


def check_binds(config: GatewayConfig) -> None:
    """Raise :class:`GatewayConfigError` for listeners that must not start as configured."""
    server = config.server
    if server.data.port == server.admin.port and _same_socket(server.data.host, server.admin.host):
        data, admin = f"{server.data.host}:{server.data.port}", f"{server.admin.host}:{server.admin.port}"
        raise GatewayConfigError(MSG_SAME_SOCKET.format(data=data, admin=admin))
    if not is_loopback(server.admin.host):
        raise GatewayConfigError(MSG_ADMIN_BIND.format(host=server.admin.host))
    if server.client_ip.mode != "forwarded" and not is_loopback(server.data.host):
        raise GatewayConfigError(MSG_PUBLIC_BIND.format(field="server.data", host=server.data.host))
