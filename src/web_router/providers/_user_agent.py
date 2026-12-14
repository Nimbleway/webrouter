"""How the clients WebRouter builds name it in ``User-Agent``, never over a caller's own."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from web_router.constants_user_agent import USER_AGENT_HEADER, WEB_ROUTER_USER_AGENT


def with_user_agent(headers: Mapping[str, Any] | None) -> dict[str, Any]:
    """``headers`` with WebRouter's ``User-Agent`` added, unless they name one already (any case, str or bytes)."""
    given = dict(headers or {})
    names = (name.decode("latin-1") if isinstance(name, bytes) else name for name in given)
    if any(name.lower() == USER_AGENT_HEADER.lower() for name in names):
        return given
    return {USER_AGENT_HEADER: WEB_ROUTER_USER_AGENT, **given}
