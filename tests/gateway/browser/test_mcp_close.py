"""What a close answers and costs, whose close passes the limits, and what ends a disabled key's session."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy.exc import OperationalError
from tests.gateway.browser.conftest import (
    FULL_MICROS,
    Client,
    Stand,
    opened,
)
from tests.gateway.mcp.conftest import call

from web_router_gateway.browser import meter as meter_module
from web_router_gateway.mcp.constants_browser import MSG_UNCONFIRMED, MSG_UNRECORDED


@pytest.mark.parametrize(
    ("status", "error", "stored", "note"),
    [
        (500, None, True, MSG_UNCONFIRMED),
        (200, httpx.ReadTimeout, True, MSG_UNCONFIRMED),  # a vendor that hangs until the library stops waiting
        (200, None, False, MSG_UNRECORDED),
        (500, None, False, MSG_UNCONFIRMED),
    ],
)
async def test_a_close_that_may_cost_the_full_price_says_so(
    gateway: Client,
    stand: Stand,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    error: type[httpx.TransportError] | None,
    stored: bool,
    note: str,
) -> None:
    def away(*_: object, **__: object) -> bool:
        raise OperationalError("settle", {}, Exception("store away"))

    stand.steel.release_status, stand.steel.release_error = status, error
    if not stored:
        monkeypatch.setattr(meter_module, "settle", away)
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        closed = await call(client, "browser_close", session)
    assert closed["isError"] is False
    assert closed["structuredContent"] == {**session, "state": "closed", "note": note}
    assert stand.holds() == [("settled", FULL_MICROS) if stored else ("held", None)]
