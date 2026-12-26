"""Which key may ask for a person, read another's session and pass its control."""

from __future__ import annotations

from tests.gateway.api.conftest import TEAM
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.conftest import Client, Stand, app_of
from tests.gateway.browser.desk import PRESS, SESSIONS, Desk, client_of, desk
from tests.gateway.browser.fleet import Fleet, fleet
from tests.gateway.mcp.conftest import call, listed

from web_router_gateway.auth import create_virtual_key
from web_router_gateway.browser import constants as c

__all__ = ["desk", "fleet"]


async def test_only_a_listed_key_of_the_same_team_passes_control(stand: Stand, fleet: Fleet) -> None:
    engine = stand.rig.engine
    agent, plain, stranger = (create_virtual_key(engine, team=team) for team in (TEAM, TEAM, "other"))
    app = app_of(stand, browser=fleet.section(takeover_keys=[agent.kid, stranger.kid]))
    clients = [client_of(app, key.token) for key in (agent, plain, stranger)]
    path = f"{SESSIONS}/{(await clients[0].post(SESSIONS)).json()['session_id']}"
    own, unlisted, other_team = [await one.post(f"{path}/control", json={"to": "person"}) for one in clients]
    unknown = await clients[2].post(f"{SESSIONS}/nothing/control", json={"to": "person"})
    refusal(unlisted, 403, "method_not_allowed")
    answers = [refusal(one, 400, "invalid_request")["message"] for one in (own, other_team, unknown)]
    assert len(set(answers)) == 1
    read, no_session = [await clients[2].get(one) for one in (path, f"{SESSIONS}/nothing")]
    assert read.status_code == 400 and read.json()["error"]["message"] == no_session.json()["error"]["message"]
    assert (await clients[0].get(path)).json()["control"] == "agent"
    refusal(await clients[1].get(path), 400, "invalid_request")
    await clients[0].delete(path)


async def test_a_listed_key_reads_a_session_but_does_not_drive_or_close_it(desk: Desk) -> None:
    assert (await desk.backend.get(desk.path)).json()["control"] == "agent"
    refusal(await desk.backend.post(f"{desk.path}/press", json=PRESS), 400, "invalid_request")
    refusal(await desk.backend.post(f"{desk.path}/request-takeover"), 400, "invalid_request")
    refusal(await desk.backend.delete(desk.path), 400, "invalid_request")
    refusal(await desk.give("nobody"), 400, "invalid_request")


async def test_the_agent_asks_over_mcp_and_cannot_pass_control_there(desk: Desk) -> None:
    session = {"session_id": desk.path.rpartition("/")[2]}
    assert "browser_request_takeover" in await listed(desk.agent)
    asked = await call(desk.agent, "browser_request_takeover", session)
    assert asked["structuredContent"]["takeover"] == "waiting"
    assert (await call(desk.agent, "browser_snapshot", session))["isError"]
    assert "browser_control" not in await listed(desk.backend)
    passed = await call(desk.backend, "browser_control", {**session, "to": "person"})
    assert "error" in passed or passed["isError"]
    assert await desk.control() == ("nobody", "waiting")


async def test_with_no_listed_key_or_on_a_vendors_session_nobody_can_be_asked(
    gateway: Client, stand: Stand, fleet: Fleet
) -> None:
    async with gateway(browser=fleet.section()) as client:
        assert "browser_request_takeover" not in await listed(client)
        path = f"{SESSIONS}/{(await client.post(SESSIONS)).json()['session_id']}"
        refusal(await client.post(f"{path}/request-takeover"), 400, "invalid_request")
        assert (await client.get(path)).json()["control"] == "agent"
        await client.delete(path)
    backend = create_virtual_key(stand.rig.engine, team=TEAM)
    app = app_of(stand, browser={"enabled": True, "takeover_keys": [backend.kid]})
    async with gateway(app) as client, client_of(app, backend.token) as other:
        assert "browser_request_takeover" not in await listed(client)
        path = f"{SESSIONS}/{(await client.post(SESSIONS)).json()['session_id']}"
        for asked in (
            await client.post(f"{path}/request-takeover"),
            await other.post(f"{path}/control", json={"to": "person"}),
        ):
            assert refusal(asked, 400, "invalid_request")["message"] == c.MSG_NO_TAKEOVER
        await client.delete(path)
