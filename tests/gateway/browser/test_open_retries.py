"""A repeated retry key never opens or charges a second session, over REST and MCP alike."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import httpx
import pytest
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.conftest import FULL_MICROS, GATE_SECONDS, MINUTE_MICROS, Client, Stand, app_of
from tests.gateway.mcp.conftest import call, refused

from web_router.mcp.browsers import BrowserSessions
from web_router_gateway.browser import meter

SESSIONS = "/v1/browser/sessions"
TWO_EACH = {"browser": {"enabled": True, "max_sessions_per_key": 2}}
RETRY = {"Idempotency-Key": "open-1"}


async def test_a_repeated_key_gets_the_session_it_opened_until_that_ends(gateway: Client, stand: Stand) -> None:
    async with gateway(**TWO_EACH) as client:
        first = (await client.post(SESSIONS, headers=RETRY)).json()
        assert (await client.post(SESSIONS, headers=RETRY)).json() == first
        over_mcp = await call(client, "browser_open", {}, idempotency_key=RETRY["Idempotency-Key"])
        assert over_mcp["structuredContent"]["session_id"] == first["session_id"]
        assert len(stand.steel.opens) == 1 and stand.holds() == [("held", None)]
        other = (await client.post(SESSIONS, headers={"Idempotency-Key": "open-2"})).json()["session_id"]
        assert other != first["session_id"]
        await client.delete(f"{SESSIONS}/{first['session_id']}")
        refusal(await client.post(SESSIONS, headers=RETRY), 409, "already_completed")
        await client.delete(f"{SESSIONS}/{other}")
    assert len(stand.steel.opens) == 2 and stand.holds() == [("settled", MINUTE_MICROS)] * 2


async def test_another_keys_retry_key_is_its_own(gateway: Client, stand: Stand) -> None:
    app = app_of(stand)
    async with gateway(app) as one, gateway(app) as two:
        ids = [(await client.post(SESSIONS, headers=RETRY)).json()["session_id"] for client in (one, two)]
        assert len(set(ids)) == 2
        for client, session_id in zip((one, two), ids, strict=True):
            await client.delete(f"{SESSIONS}/{session_id}")


async def test_repeats_sent_together_open_one_session(gateway: Client, stand: Stand) -> None:
    stand.steel.gate = asyncio.Event()
    async with gateway(**TWO_EACH) as client:
        sent = [asyncio.create_task(client.post(SESSIONS, headers=RETRY)) for _ in range(10)]
        done: set[asyncio.Task[httpx.Response]] = set()
        while len(done) < 9:
            done, _ = await asyncio.wait(sent, timeout=5, return_when=asyncio.FIRST_COMPLETED)
            await asyncio.sleep(0.01)
        for task in done:
            assert refusal(task.result(), 409, "request_in_progress")["details"]["retryable"] is True
        stand.steel.gate.set()
        answers = await asyncio.gather(*sent)
        (session_id,) = [answer.json()["session_id"] for answer in answers if answer.status_code == 200]
        await client.delete(f"{SESSIONS}/{session_id}")
    assert len(stand.steel.opens) == 1 and stand.holds() == [("settled", MINUTE_MICROS)]


async def test_a_session_is_not_handed_out_before_its_open_ends(
    gateway: Client, stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate, has_page, real = asyncio.Event(), asyncio.Event(), BrowserSessions.open

    async def slow(self: BrowserSessions, opener: Any) -> str:
        session_id = await real(self, opener)
        has_page.set()
        await asyncio.wait_for(gate.wait(), GATE_SECONDS)
        return session_id

    monkeypatch.setattr(BrowserSessions, "open", slow)
    async with gateway() as client:
        opening = asyncio.create_task(client.post(SESSIONS, headers=RETRY))
        await asyncio.wait_for(has_page.wait(), 5)
        refusal(await client.post(SESSIONS, headers=RETRY), 409, "request_in_progress")
        assert "still opening" in refusal(await client.post(SESSIONS), 400, "invalid_request")["message"]
        gate.set()
        await client.delete(f"{SESSIONS}/{(await opening).json()['session_id']}")
    assert len(stand.steel.opens) == 1


async def test_a_session_that_is_ending_is_neither_handed_out_nor_named(gateway: Client, stand: Stand) -> None:
    async with gateway() as client:
        path = f"{SESSIONS}/{(await client.post(SESSIONS, headers=RETRY)).json()['session_id']}"
        stand.steel.gate = asyncio.Event()
        ending = asyncio.create_task(client.delete(path))
        async with asyncio.timeout(5):
            while not stand.steel.releases:
                await asyncio.sleep(0.01)
        refusal(await client.post(SESSIONS, headers=RETRY), 409, "already_completed")
        assert "still opening or ending" in refusal(await client.post(SESSIONS), 400, "invalid_request")["message"]
        stand.steel.gate.set()
        assert (await ending).status_code == 200


async def test_a_refused_open_frees_the_key(gateway: Client, stand: Stand) -> None:
    stand.steel.open_status = 401
    async with gateway() as client:
        refusal(await client.post(SESSIONS, headers=RETRY), 502, "provider_error")
        stand.steel.open_status = 200
        again = await client.post(SESSIONS, headers=RETRY)
        assert again.status_code == 200
        refusal(await client.post(SESSIONS, headers={"Idempotency-Key": "open-2"}), 400, "invalid_request")
        await client.delete(f"{SESSIONS}/{again.json()['session_id']}")
        assert (await client.post(SESSIONS, headers={"Idempotency-Key": "open-2"})).status_code == 200
    assert len(stand.steel.opens) == 3 and stand.holds()[:2] == [("settled", 0), ("settled", MINUTE_MICROS)]


async def test_an_open_stopped_before_its_vendor_was_asked_frees_the_key(
    gateway: Client, stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    holding, goes_on, reserve = threading.Event(), threading.Event(), meter.reserve_hold

    def slow(*args: Any) -> None:
        holding.set()
        goes_on.wait(5)
        reserve(*args)

    async with gateway(**TWO_EACH) as client:
        with monkeypatch.context() as patched:
            patched.setattr(meter, "reserve_hold", slow)
            opening = asyncio.create_task(client.post(SESSIONS, headers=RETRY))
            assert await asyncio.to_thread(holding.wait, 5)
            opening.cancel()
            await asyncio.wait({opening})
            goes_on.set()
            async with asyncio.timeout(5):
                while stand.holds() != [("settled", 0)]:
                    await asyncio.sleep(0.01)
        again = await client.post(SESSIONS, headers=RETRY)
        assert again.status_code == 200, again.text
        await client.delete(f"{SESSIONS}/{again.json()['session_id']}")
    assert len(stand.steel.opens) == 1


async def test_an_open_stopped_once_its_vendor_was_asked_keeps_the_key(gateway: Client, stand: Stand) -> None:
    stand.steel.gate = asyncio.Event()
    async with gateway() as client:
        opening = asyncio.create_task(client.post(SESSIONS, headers=RETRY))
        async with asyncio.timeout(5):
            while not stand.steel.opens:
                await asyncio.sleep(0.01)
        opening.cancel()
        await asyncio.wait({opening})
        stand.steel.gate.set()
        async with asyncio.timeout(5):
            while stand.holds()[0][0] != "settled":
                await asyncio.sleep(0.01)
        refusal(await client.post(SESSIONS, headers=RETRY), 409, "outcome_uncertain")
    assert len(stand.steel.opens) == 1


async def test_an_open_whose_outcome_was_lost_is_not_tried_again(gateway: Client, stand: Stand) -> None:
    stand.steel.open_error = httpx.ReadTimeout
    async with gateway() as client:
        refusal(await client.post(SESSIONS, headers=RETRY), 502, "provider_error")
        stand.steel.open_error = None
        refusal(await client.post(SESSIONS, headers=RETRY), 409, "outcome_uncertain")
    assert len(stand.steel.opens) == 1 and stand.holds() == [("settled", FULL_MICROS)]


async def test_an_ambiguous_or_mistyped_key_opens_nothing(gateway: Client, stand: Stand) -> None:
    headers = [("Idempotency-Key", "a"), ("Idempotency-Key", "b")]
    async with gateway() as client:
        refusal(await client.post(SESSIONS, headers=headers), 400, "invalid_request")
        refused(await call(client, "browser_open", {}, idempotency_key=7), "invalid_request")
        named = await client.post(SESSIONS, json={"session_id": "browser-1"})
        assert "does not take session_id" in refusal(named, 400, "invalid_request")["message"]
    assert not stand.steel.opens


async def test_a_mistyped_key_does_not_keep_a_session_from_its_close(gateway: Client, stand: Stand) -> None:
    async with gateway() as client:
        session = {"session_id": (await client.post(SESSIONS)).json()["session_id"]}
        assert not (await call(client, "browser_close", session, idempotency_key=7)).get("isError")
    assert stand.holds() == [("settled", MINUTE_MICROS)]
