"""Check the process's proxy and CA variables before any vendor client is built from them.

The HTTP clients of the backends and the data APIs read ``HTTPS_PROXY``, ``NO_PROXY`` and ``SSL_CERT_FILE``
themselves. A malformed value fails every call, and the client's own error can quote part of a proxy password.
"""

from __future__ import annotations

import os

import httpx

from web_router_gateway.constants_providers import (
    CA_DIR_VARIABLE,
    CA_FILE_VARIABLE,
    MSG_CA_DIR_INVALID,
    MSG_CA_FILE_INVALID,
    MSG_NO_PROXY_INVALID,
    MSG_PROXY_INVALID,
    PROXY_VARIABLES,
)
from web_router_gateway.errors import GatewayConfigError


def check_outbound() -> None:
    """Refuse a proxy, bypass or CA variable no client can be built from.

    Raises:
        GatewayConfigError: naming the variable, never its value.
    """
    _check_ca()
    try:
        httpx.Client().close()  # reads the variables exactly as the vendors' clients do
    except Exception:
        name = next((name for name in PROXY_VARIABLES if not _usable(os.environ.get(name))), None)
        message = MSG_PROXY_INVALID.format(name=name) if name else MSG_NO_PROXY_INVALID
        raise GatewayConfigError(message) from None


def _check_ca() -> None:
    if not os.environ.get(CA_FILE_VARIABLE):
        directory = os.environ.get(CA_DIR_VARIABLE)
        if directory and not os.path.isdir(directory):  # OpenSSL accepts a missing one, then trusts nothing
            raise GatewayConfigError(MSG_CA_DIR_INVALID)
        return
    try:
        httpx.create_ssl_context()
    except OSError:  # unreadable, or no certificate in it: ssl.SSLError is an OSError
        raise GatewayConfigError(MSG_CA_FILE_INVALID) from None


def _usable(proxy: str | None) -> bool:
    if not proxy:
        return True
    try:
        httpx.Client(proxy=proxy if "://" in proxy else f"http://{proxy}", trust_env=False).close()
    except Exception:  # a bad port, an unknown scheme, or SOCKS without its package
        return False
    return True
