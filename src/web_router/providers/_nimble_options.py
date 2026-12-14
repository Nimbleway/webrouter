"""The SDK options the Nimble clients WebRouter builds are given: its labels, and the environment kept out.

Kept apart from :mod:`web_router.providers._nimble_clients` so that module stays small.
"""

from __future__ import annotations

import os
from typing import Any

from nimble_python import omit

from web_router.constants_nimble import ENV_NIMBLE_CUSTOM_HEADERS, NIMBLE_CLIENT_SOURCE, NIMBLE_SDK_BASE_URL
from web_router.providers._user_agent import with_user_agent


def labelled(client_kwargs: dict[str, Any]) -> dict[str, Any]:
    """SDK kwargs naming WebRouter in ``X-Client-Source`` and ``User-Agent``, unless the caller set either."""
    return {
        "client_source": NIMBLE_CLIENT_SOURCE,
        **client_kwargs,
        "default_headers": with_user_agent(client_kwargs.get("default_headers")),
    }


def unread(client_kwargs: dict[str, Any]) -> dict[str, Any]:
    """SDK kwargs that keep the SDK's own environment reads out of a client built not to read it.

    For an unset key, host or header the SDK reads ``NIMBLE_API_KEY``, ``NIMBLE_BASE_URL`` and
    ``NIMBLE_CUSTOM_HEADERS``: each is given here instead -- no key, the SDK's host, and every header that
    variable names omitted unless the caller set it -- so a key passed in code never reaches another host.
    """
    launch = (os.environ.get(ENV_NIMBLE_CUSTOM_HEADERS) or "").split("\n")
    omitted = {line.split(":", 1)[0].strip(): omit for line in launch if ":" in line}
    headers = {**omitted, **(client_kwargs.get("default_headers") or {})}
    return {"api_key": "", "base_url": NIMBLE_SDK_BASE_URL, **client_kwargs, "default_headers": headers}
