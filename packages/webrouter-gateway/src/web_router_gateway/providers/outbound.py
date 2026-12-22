"""Check the process's proxy and CA variables before any vendor client is built from them.

The HTTP clients of the backends and the data APIs read ``HTTPS_PROXY``, ``NO_PROXY`` and ``SSL_CERT_FILE``
themselves. A malformed value fails every call, and the client's own error can quote part of a proxy password.
"""

from __future__ import annotations

import os
from contextlib import suppress
from urllib.request import getproxies, proxy_bypass

import httpx

from web_router_gateway.constants_providers import (
    BYPASS_VARIABLE,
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
    # Both errors are raised after the client's own is gone: raised while handling it, they would carry it along.
    with suppress(Exception):
        httpx.Client().close()  # reads the variables exactly as the vendors' clients do
        return
    name = next((name for name in map(_as_set, PROXY_VARIABLES) if not _usable(os.environ.get(name))), None)
    message = MSG_PROXY_INVALID if name else MSG_NO_PROXY_INVALID
    raise GatewayConfigError(message.format(name=name or _as_set(BYPASS_VARIABLE)))


def transport_for(address: str) -> httpx.HTTPTransport:
    """A transport to ``address`` through the proxy the variables name for it, for a caller that cannot use
    ``httpx.Client``: that reads them itself, but logs every URL it calls."""
    url, proxies = httpx.URL(address), getproxies()
    proxy = proxies.get(url.scheme) or proxies.get("all")
    if not proxy or proxy_bypass(url.host) or proxy_bypass(url.netloc.decode()):
        return httpx.HTTPTransport()
    return httpx.HTTPTransport(proxy=_with_scheme(proxy))


def _with_scheme(proxy: str) -> str:
    return proxy if "://" in proxy else f"http://{proxy}"


def _as_set(variable: str) -> str:
    """The form of ``variable`` the clients read: the lower-case one when it is set, even to nothing."""
    return variable if variable in os.environ else variable.upper()


def _check_ca() -> None:
    if not os.environ.get(CA_FILE_VARIABLE):
        directories = os.environ.get(CA_DIR_VARIABLE)
        # OpenSSL reads a list of directories and skips the missing ones; with none left it trusts nothing.
        if directories and not any(map(os.path.isdir, directories.split(os.pathsep))):
            raise GatewayConfigError(MSG_CA_DIR_INVALID)
        return
    with suppress(OSError):  # unreadable, or no certificate in it: ssl.SSLError is an OSError
        httpx.create_ssl_context()
        return
    raise GatewayConfigError(MSG_CA_FILE_INVALID)


def _usable(proxy: str | None) -> bool:
    if not proxy:
        return True
    try:
        httpx.Client(proxy=_with_scheme(proxy), trust_env=False).close()
    except Exception:  # a bad port, an unknown scheme, or SOCKS without its package
        return False
    return True
