"""REST sessions on the operator's own workers: driven, capped and retried like a vendor's."""

from __future__ import annotations

from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.conftest import Client, Stand, app_of
from tests.gateway.browser.fleet import MINUTE, SECOND, Fleet, fleet
from tests.gateway.browser_worker.conftest import Worker

__all__ = ["fleet"]

SESSIONS = "/v1/browser/sessions"
RETRY = {"Idempotency-Key": "open-1"}


async def test_a_worker_session_is_driven_and_charged_over_rest(gateway: Client, stand: Stand, fleet: Fleet) -> None:
    async with gateway(browser=fleet.section()) as client:
        path = f"{SESSIONS}/{(await client.post(SESSIONS)).json()['session_id']}"
        went = await client.post(f"{path}/goto", json={"url": "https://example.com/"})
        assert went.status_code == 200, went.text
        assert (await client.get(path)).json()["cost_usd"] == "0.002"
        assert (await client.delete(path)).json()["state"] == "closed"
    assert fleet.one.finished.is_set() and stand.holds() == [("settled", MINUTE)]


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
