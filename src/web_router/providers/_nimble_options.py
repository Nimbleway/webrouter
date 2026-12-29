"""What the Nimble clients WebRouter builds are given: its labels, and the host and headers the environment sets.

Kept apart from :mod:`web_router.providers._nimble_clients` so that module stays small.
"""

from __future__ import annotations

import os
from typing import Any

from web_router.constants_nimble import ENV_NIMBLE_BASE_URL, ENV_NIMBLE_CUSTOM_HEADERS, NIMBLE_CLIENT_SOURCE
from web_router.providers._user_agent import with_user_agent


def labelled(client_kwargs: dict[str, Any]) -> dict[str, Any]:
    """Client kwargs naming WebRouter in ``X-Client-Source`` and ``User-Agent``, unless the caller set either."""
    return {
        "client_source": NIMBLE_CLIENT_SOURCE,
        **client_kwargs,
        "default_headers": with_user_agent(client_kwargs.get("default_headers")),
    }


def from_environment(client_kwargs: dict[str, Any]) -> dict[str, Any]:
    """Client kwargs with ``NIMBLE_BASE_URL`` and ``NIMBLE_CUSTOM_HEADERS`` read in, under whatever the caller set.

    Called only for a provider that reads the environment: one built not to
    gets neither, so a key passed in code never reaches a host or carries a
    header that only whoever launched the process chose.
    """
    launch: dict[str, str] = {}
    for line in (os.environ.get(ENV_NIMBLE_CUSTOM_HEADERS) or "").split("\n"):
        name, colon, value = line.partition(":")
        if colon:
            launch[name.strip()] = value.strip()
    base_url = client_kwargs.get("base_url") or os.environ.get(ENV_NIMBLE_BASE_URL) or None
    headers = {**launch, **(client_kwargs.get("default_headers") or {})}
    return {**client_kwargs, "base_url": base_url, "default_headers": headers}
