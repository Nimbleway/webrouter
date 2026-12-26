"""The browser sessions over REST: the tools of ``/mcp`` with REST's answers, errors and names."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import jsonschema
import pytest
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.conftest import FULL_MICROS, MINUTE_MICROS, Client, Stand, app_of, opened
from tests.gateway.browser.pages import CDP_URL, SECRET, URL
from tests.gateway.execution.conftest import SET
from tests.gateway.mcp.conftest import call

from web_router_gateway.api import constants as c
from web_router_gateway.api import openapi_document
from web_router_gateway.browser import Session
from web_router_gateway.browser.constants import MAX_PAGE_TEXT
from web_router_gateway.browser.term import Term
from web_router_gateway.execution import Grant

SESSIONS = "/v1/browser/sessions"
ONE = SESSIONS + "/{session_id}"


async def rest_opened(client: httpx.AsyncClient) -> str:
    return f"{SESSIONS}/{documented(await client.post(SESSIONS), 'post', SESSIONS)['session_id']}"


def documented(response: httpx.Response, method: str, path: str) -> dict[str, Any]:
    """The answer, after checking it is a success the OpenAPI document describes, field for field."""
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store" and response.headers["x-webrouter-request-id"]
    document, body = openapi_document(), response.json()
    schema = document["paths"][path][method]["responses"]["200"]["content"]["application/json"]["schema"]
    jsonschema.validate(body, {**schema, "additionalProperties": False, "components": document["components"]})
    return dict(body)


async def test_a_session_is_driven_and_charged_over_rest(
    gateway: Client, stand: Stand, page: list[tuple[str, dict[str, Any]]]
) -> None:
    async with gateway() as client:
        session = await rest_opened(client)
        went = documented(await client.post(f"{session}/goto", json={"url": URL}), "post", ONE + "/goto")
        looked = documented(await client.post(f"{session}/snapshot", json={}), "post", ONE + "/snapshot")
        shot = documented(await client.post(f"{session}/screenshot"), "post", ONE + "/screenshot")
        read = documented(await client.post(f"{session}/read"), "post", ONE + "/read")
        twice = [("Idempotency-Key", "a"), ("Idempotency-Key", "b")]  # which only an open reads, and only a POST's body
        closed = documented(await client.request("DELETE", session, headers=twice, content=b"["), "delete", ONE)
        refusal(await client.get(session), 400, "invalid_request")
    assert (went["title"], went["status_code"], went["origin"]) == ("Example", 200, "web page")
    assert "[ref=e1]" in looked["tree"] and shot["png"] == "iVBORw==" and "Hello" in read["document"]["content"]
    assert closed == {"session_id": session.rpartition("/")[2], "state": "closed"}
    assert [name for name, _ in page] == ["goto", "snapshot", "screenshot", "read"]
    assert stand.holds() == [("settled", MINUTE_MICROS)] and not stand.steel.running


async def test_a_session_opened_over_mcp_is_the_same_one_over_rest(gateway: Client, stand: Stand) -> None:
    async with gateway() as client:
        session_id = await opened(client)
        over_rest = documented(await client.get(f"{SESSIONS}/{session_id}"), "get", ONE)
        over_mcp = await call(client, "browser_status", {"session_id": session_id})
        await client.delete(f"{SESSIONS}/{session_id}")
    assert over_mcp["structuredContent"] == over_rest
    assert over_rest == {
        "session_id": session_id,
        "state": "open",
        "control": "agent",
        "seconds_left": 600,
        "cost_usd": "0.001667",
    }
    assert not stand.steel.running


async def test_only_the_key_that_opened_a_session_reaches_it(gateway: Client, stand: Stand, page: list[Any]) -> None:
    app = app_of(stand)
    async with gateway(app) as owner, gateway(app) as other:
        session = await rest_opened(owner)
        for path in (session, f"{SESSIONS}/browser_unknown"):
            answers = [await other.get(path), await other.delete(path), await other.post(f"{path}/read")]
            assert {refusal(answer, 400, "invalid_request")["message"] for answer in answers} == {
                "no open browser session of this key has that id; open one with POST /v1/browser/sessions"
            }
        assert page == [] and (await owner.delete(session)).status_code == 200


async def test_the_routes_need_the_grant_and_a_gateway_that_offers_them(gateway: Client, stand: Stand) -> None:
    for app in (app_of(stand, Grant(SET)), app_of(stand, offered=False)):
        async with gateway(app) as client:
            refusal(await client.post(SESSIONS), 403, "method_not_allowed")
            refusal(await client.get(f"{SESSIONS}/browser_1"), 403, "method_not_allowed")
    assert not stand.steel.opens


@pytest.mark.parametrize(
    ("path", "sent", "says"),
    [
        ("", {"json": {"provider": "local"}}, "does not take provider"),
        ("", {"json": [1]}, c.MSG_BAD_JSON),
        ("/s/goto", {}, "'goto' needs a 'url'"),
        ("/s/goto", {"json": {"url": 5}}, "type string"),
        ("/s/goto", {"json": {"url": URL, "session_id": "other"}}, "the path names the session"),
        ("/s/read", {"content": b" "}, c.MSG_BAD_JSON),
        ("/s/read", {"json": {"timeout": 10**400}}, "so large a 'timeout'"),
        ("/s/read", {"content": b'{"\\ud800": 1}'}, "does not take ?"),
    ],
)
async def test_a_bad_body_is_refused_in_rests_words(
    gateway: Client, stand: Stand, path: str, sent: dict[str, Any], says: str
) -> None:
    async with gateway() as client:
        message = refusal(await client.post(SESSIONS + path, **sent), 400, "invalid_request")["message"]
        refusal(await client.post(f"{SESSIONS}/s/close"), 404, "route_not_found")
    assert says in message and "browser_" not in message
    assert not stand.steel.opens


async def test_no_answer_or_error_carries_the_sessions_secrets_or_names_a_tool(
    gateway: Client, page: list[Any]
) -> None:
    async with gateway() as client:
        opened = await client.post(SESSIONS)
        session = f"{SESSIONS}/{opened.json()['session_id']}"
        answers = [
            opened,
            await client.post(f"{session}/snapshot"),
            await client.post(f"{session}/read"),
            await client.post(f"{session}/click", json={"ref": "e1"}),
            await client.post(f"{session}/goto", json={"url": CDP_URL}),
            await client.delete(session),
        ]
    assert [answer.status_code for answer in answers] == [200, 200, 200, 400, 400, 200]
    text = " ".join(answer.text for answer in answers).replace(session.rpartition("/")[2], "")
    for hidden in (SECRET, "steel-session-1", "connect.steel.dev", "browser_", "fetch_raw"):
        assert hidden not in text


@pytest.mark.parametrize("over", [0, 1])
async def test_a_read_carries_the_whole_page_up_to_the_text_limit(
    gateway: Client, page: list[Any], page_text: Any, over: int
) -> None:
    page_text("x" * (MAX_PAGE_TEXT - len(URL) + over))
    async with gateway() as client:
        session = await rest_opened(client)
        response = await client.post(f"{session}/read", json={"timeout": 500, "format": "text"})
        read = documented(response, "post", ONE + "/read")
        await client.delete(session)
    assert len(read["document"]["content"]) >= MAX_PAGE_TEXT - len(URL)
    assert "timeout" in read["note"] and "120" in read["note"]
    assert "Cut to fit" not in read["note"] and "fetch_raw" not in read["note"]
    assert ("its end is missing" in read["note"]) is bool(over)


async def test_a_close_is_never_held_back_and_says_when_the_end_was_not_confirmed(
    gateway: Client, stand: Stand
) -> None:
    async with gateway(limits={"key": {"rpm": 1}}) as client:
        session = await rest_opened(client)
        refusal(await client.get(session), 429, "rate_limited")
        stand.steel.release_status = 500
        closed = documented(await client.delete(session), "delete", ONE)
    assert "all that was held for it is charged" in closed["note"] and stand.holds() == [("settled", FULL_MICROS)]


@pytest.mark.parametrize(("method", "says"), [("GET", c.MSG_STOPPING_READ), ("DELETE", c.MSG_STOPPING)])
async def test_a_call_a_stop_cuts_off_answers_503(
    gateway: Client, monkeypatch: pytest.MonkeyPatch, method: str, says: str
) -> None:
    def cut(*_: object) -> None:
        raise asyncio.CancelledError(c.CUT_OFF_AT_STOP)

    async with gateway() as client:
        session = await rest_opened(client)
        with monkeypatch.context() as patched:
            patched.setattr(Term, "seconds_left", cut)
            patched.setattr(Session, "close", cut)
            assert refusal(await client.request(method, session), 503, "gateway_stopping")["message"] == says
        await client.delete(session)


def test_every_documented_refusal_of_a_session_call_has_its_code() -> None:
    paths = openapi_document()["paths"]
    assert "invalid_request" in json.dumps(paths[ONE]["get"]["responses"]["400"])
    assert "method_not_allowed" in json.dumps(paths[ONE + "/goto"]["post"]["responses"]["403"])
    assert "429" in paths[ONE]["get"]["responses"] and "429" not in paths[ONE]["delete"]["responses"]
    assert "session_id" not in json.dumps(paths[ONE + "/goto"]["post"]["requestBody"])


def test_the_documented_body_of_a_click_names_one_target_in_rests_words() -> None:
    body = openapi_document()["paths"][ONE + "/click"]["post"]["requestBody"]
    schema = body["content"]["application/json"]["schema"]
    takes = jsonschema.Draft202012Validator(schema).is_valid
    ref, selector = {"ref": "e1"}, {"selector": "a"}
    assert body["required"] and takes(ref) and takes(selector) and not takes({}) and not takes(ref | selector)
    assert "latest `snapshot`" in schema["properties"]["ref"]["description"]
