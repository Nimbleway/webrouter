"""How the clients WebRouter builds name it in ``User-Agent``, never over a caller's own."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from typing import Any

from web_router.constants_user_agent import USER_AGENT_HEADER, WEB_ROUTER_USER_AGENT


def with_user_agent(headers: Mapping[str, Any] | None) -> dict[str, Any]:
    """``headers`` with WebRouter's ``User-Agent`` added, unless they name one already (any case, str or bytes)."""
    given = dict(headers or {})
    names = (name.decode("latin-1") if isinstance(name, bytes) else name for name in given)
    if any(name.lower() == USER_AGENT_HEADER.lower() for name in names):
        return given
    return {USER_AGENT_HEADER: WEB_ROUTER_USER_AGENT, **given}


def label(owner: object, attribute: str) -> None:
    """Set WebRouter's ``User-Agent`` on the headers of ``owner``'s ``attribute``, an SDK's own HTTP session.

    Best effort: an SDK release that renames the attribute must not stop its calls.
    """
    with suppress(AttributeError):
        getattr(owner, attribute).headers[USER_AGENT_HEADER] = WEB_ROUTER_USER_AGENT
