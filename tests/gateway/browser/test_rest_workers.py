"""REST sessions on the operator's own workers: driven, capped and retried like a vendor's."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.conftest import MAY_BROWSE, Client, Stand, app_of
from tests.gateway.browser.fleet import MINUTE, SECOND, Fleet, fleet
from tests.gateway.browser_worker.conftest import Worker
from tests.gateway.execution.conftest import SET

from web_router_gateway.browser.constants import MSG_NOT_EXTENDED
from web_router_gateway.browser_worker.constants import MSG_PROXY_REFUSED
from web_router_gateway.browser_worker.session import AddressRefused
from web_router_gateway.execution import Grant

__all__ = ["fleet"]

SESSIONS = "/v1/browser/sessions"
RETRY = {"Idempotency-Key": "open-1"}


async def test_a_worker_session_costs_nothing_for_the_wait_for_a_free_worker(
    gateway: Client, stand: Stand, fleet: Fleet
) -> None:
    async def busy(_: httpx.Request) -> httpx.Response:
        stand.clock.now += 61
        fleet.answering = None
        return httpx.Response(409, json={"error": {"type": "busy", "detail": "busy"}})

    fleet.workers[SECOND], fleet.answering = Worker(), busy
    async with gateway(browser=fleet.section()) as client:
        path = f"{SESSIONS}/{(await client.post(SESSIONS)).json()['session_id']}"
        went = await client.post(f"{path}/goto", json={"url": "https://example.com/"})
        assert went.status_code == 200, went.text
        assert (await client.get(path)).json()["cost_usd"] == "0.002"
        assert (await client.delete(path)).json()["state"] == "closed"
    assert stand.holds() == [("settled", MINUTE)]


async def test_a_key_may_hold_several_sessions_up_to_its_teams_cap(gateway: Client, stand: Stand, fleet: Fleet) -> None:
    fleet.workers[SECOND] = Worker()
    app = app_of(stand, browser=fleet.section(max_sessions_per_key=2, max_sessions_per_team=2))
    async with gateway(app) as one, gateway(app) as other:
        ids = [(await one.post(SESSIONS)).json()["session_id"] for _ in range(2)]
        message = refusal(await one.post(SESSIONS), 400, "invalid_request")["message"]
        assert all(session_id in message for session_id in ids)
        assert "team" in refusal(await other.post(SESSIONS), 503, "gateway_busy")["message"]
        for session_id in ids:
            await one.delete(f"{SESSIONS}/{session_id}")


async def test_an_open_no_worker_took_is_free_and_frees_its_retry_key(
    gateway: Client, stand: Stand, fleet: Fleet
) -> None:
    worker = fleet.workers.popitem()
    async with gateway(browser=fleet.section()) as client:
        refusal(await client.post(SESSIONS, headers=RETRY), 503, "gateway_busy")
        fleet.workers.update([worker])
        opened = await client.post(SESSIONS, headers=RETRY)
        assert opened.status_code == 200, opened.text
        await client.delete(f"{SESSIONS}/{opened.json()['session_id']}")
    assert stand.holds() == [("settled", 0), ("settled", MINUTE)]


async def test_a_page_the_worker_refuses_is_a_refusal_and_leaves_the_session_open(
    gateway: Client, fleet: Fleet
) -> None:
    async def refuses(**_: Any) -> None:
        raise AddressRefused(MSG_PROXY_REFUSED)

    fleet.one.handle.goto = refuses  # type: ignore[method-assign]
    async with gateway(browser=fleet.section()) as client:
        path = f"{SESSIONS}/{(await client.post(SESSIONS)).json()['session_id']}"
        went = await client.post(f"{path}/goto", json={"url": "https://example.com/"})
        assert f"goto refused: {MSG_PROXY_REFUSED}." in refusal(went, 400, "invalid_request")["message"]
        assert (await client.get(path)).json()["state"] == "open"
        await client.delete(path)


async def test_every_answer_warns_of_a_session_that_ends_for_want_of_budget(
    gateway: Client, stand: Stand, fleet: Fleet
) -> None:
    capped = Grant(SET, methods=MAY_BROWSE.methods, max_cost_micros=5 * MINUTE)
    async with gateway(app_of(stand, capped, browser=fleet.section())) as client:
        opened = (await client.post(SESSIONS, headers=RETRY)).json()
        path = f"{SESSIONS}/{opened['session_id']}"
        assert "note" not in (await client.get(path)).json()
        stand.clock.now += 200
        await asyncio.sleep(0.05)
        warning = MSG_NOT_EXTENDED.format(seconds=100)
        assert (await client.get(path)).json()["note"] == warning
        assert (await client.post(f"{path}/press", json={"key": "Enter"})).json()["note"] == warning
        again = (await client.post(SESSIONS, headers=RETRY)).json()
        assert again == {**opened, "note": f"{opened['note']} {warning}"}
        await client.delete(path)
