"""A caller's own Nimble client, in whichever form it comes, as the :class:`AsyncNimbleClient` providers call.

Three forms are taken: an ``httpx.AsyncClient`` whose headers carry the
caller's credential, the preferred one; an :class:`AsyncNimbleClient`, as it
is; and, deprecated, ``AsyncNimble`` from Nimble's own Python package. That
package is never imported: its client is recognised by the settings it
exposes and read only through its public ones, on a new connection pool.
"""

from __future__ import annotations

import warnings
from typing import Any

import httpx

from web_router.constants_nimble import NIMBLE_SDK_CLIENT_DEPRECATED
from web_router.providers._nimble_base import OMIT
from web_router.providers._nimble_http import AsyncNimbleClient


def adopt(client: Any) -> AsyncNimbleClient:
    """``client`` as an :class:`AsyncNimbleClient` that sends what it would have sent.

    Raises:
        TypeError: for anything else, which could not carry a credential to Nimble.
    """
    if isinstance(client, AsyncNimbleClient):
        return client
    if isinstance(client, httpx.AsyncClient):
        return AsyncNimbleClient(http_client=client, base_url=str(client.base_url) or None)
    if callable(getattr(client, "with_options", None)) and isinstance(getattr(client, "default_headers", None), dict):
        warnings.warn(NIMBLE_SDK_CLIENT_DEPRECATED, FutureWarning, stacklevel=4)
        return _from_sdk(client)
    raise TypeError(f"async_client must be an httpx.AsyncClient or an AsyncNimbleClient, not {type(client).__name__}")


def _from_sdk(client: Any) -> AsyncNimbleClient:
    """Nimble's own ``AsyncNimble``: its key, host, limits and every header it sends, labels included."""
    headers = {
        name: OMIT if type(value).__name__ == "Omit" else value for name, value in client.default_headers.items()
    }
    return AsyncNimbleClient(
        api_key=getattr(client, "api_key", None),
        base_url=str(client.base_url),
        timeout=client.timeout,
        max_retries=client.max_retries,
        default_headers=headers,
    )
