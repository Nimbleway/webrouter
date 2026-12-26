"""Who controls a browser session, for its agent, which may ask for a person, and for a key that may take it over."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from web_router.constants import MCP_ARG_SESSION_ID
from web_router.exceptions import PageClosedError
from web_router_gateway.api import constants_browser as f
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.api.routes import usd
from web_router_gateway.auth import Principal
from web_router_gateway.browser import Browsers, Session
from web_router_gateway.browser import constants as c
from web_router_gateway.browser.control import Control, Holder
from web_router_gateway.mcp import constants_browser as b


def status(session: Session) -> dict[str, Any]:
    """Where ``session`` stands."""
    holder, takeover = session.control.state() if session.control else (Holder.AGENT, None)
    stands = {
        MCP_ARG_SESSION_ID: session.id,
        f.STATE: f.CLOSING if session.closing() else f.OPEN,
        f.CONTROL: holder.value,
        **({f.TAKEOVER: takeover.value} if takeover else {}),
        f.SECONDS_LEFT: session.term.seconds_left(),
        f.COST_USD: usd(session.cost_micros()),
    }
    return warned(stands, session)


def warned(payload: dict[str, Any], session: Session) -> dict[str, Any]:
    """``payload``, its note ending with the warning of a session that ends early for want of budget."""
    warning = session.term.warning()
    return {**payload, f.NOTE: f"{payload.get(f.NOTE) or ''} {warning}".strip()} if warning else payload


def ask_for_person(browsers: Browsers, session: Session) -> dict[str, Any]:
    """Have ``session`` wait for a person, on behalf of its agent."""
    if not browsers.settings.takeover_keys:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_NOBODY_TO_ASK)
    if session.closing():
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_NOT_OPEN)
    _control(session).ask_for_person()
    return warned({**status(session), f.NOTE: b.MSG_ASKED}, session)


async def pass_control(browsers: Browsers, principal: Principal, given: Mapping[str, Any]) -> dict[str, Any]:
    """Give the session to a person or back to its agent, on behalf of a key that may take it over."""
    session = browsers.find_to_take_over(principal, given[MCP_ARG_SESSION_ID])
    control, to = _control(session), given[b.ARG_TO]
    if to not in (Holder.PERSON, Holder.AGENT):
        raise ApiError(ApiCode.INVALID_REQUEST, b.MSG_BAD_HOLDER)
    try:
        await (control.to_person() if to == Holder.PERSON else control.to_agent())
    except (PageClosedError, ApiError) as exc:
        if session.closing():
            raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_NOT_FOR_TAKEOVER) from None
        if isinstance(exc, ApiError):
            raise
        session.end()
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_WORKER_LOST) from None
    return status(session)


def _control(session: Session) -> Control:
    if session.control is None:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_NO_TAKEOVER)
    return session.control
