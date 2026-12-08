"""How the clients WebRouter builds name it in ``User-Agent``, never over a caller's own."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from web_router.constants_user_agent import USER_AGENT_HEADER, WEB_ROUTER_USER_AGENT


def with_user_agent(headers: Mapping[str, Any] | None) -> dict[str, Any]:
    """``headers`` with WebRouter's ``User-Agent`` added, unless they already name one in any letter case."""
    given = dict(headers or {})
    if any(name.lower() == USER_AGENT_HEADER.lower() for name in given):
        return given
    return {USER_AGENT_HEADER: WEB_ROUTER_USER_AGENT, **given}
