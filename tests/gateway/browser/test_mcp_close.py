"""What a close answers and costs, whose close passes the limits, and what ends a disabled key's session."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from sqlalchemy.exc import OperationalError
from tests.gateway.browser.conftest import (
    FULL_MICROS,
    Client,
    Stand,
    app_of,
    opened,
    until,
)
from tests.gateway.mcp.conftest import call, refused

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


async def test_only_a_close_of_the_keys_own_session_passes_its_limits(gateway: Client, stand: Stand) -> None:
    app = app_of(stand, limits={"key": {"rpm": 3}})
    async with gateway(app) as owner, gateway(app) as other:
        foreign, unknown = {"session_id": await opened(owner)}, {"session_id": "none"}
        own = {"session_id": await opened(other)}
        for code in ("invalid_request", "rate_limited"):  # the open and two closes are the three calls allowed
            first, second = [refused(await call(other, "browser_close", one), code) for one in (foreign, unknown)]
            assert first["message"] == second["message"]
        assert len(stand.steel.running) == 2
        assert (await call(other, "browser_close", own))["isError"] is False


async def test_a_close_without_an_id_counts_while_the_session_opens(gateway: Client, stand: Stand) -> None:
    stand.steel.gate = asyncio.Event()
    async with gateway(limits={"key": {"rpm": 1}}) as client, asyncio.TaskGroup() as group:
        opening = group.create_task(opened(client))
        await until(lambda: stand.steel.opens)
        refused(await call(client, "browser_close", {}), "rate_limited")
        stand.steel.gate.set()
        await opening
