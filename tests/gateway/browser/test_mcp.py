"""The ``browser_*`` tools over ``/mcp``: who is offered them, what they answer, and what no answer carries."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.gateway.browser.conftest import FULL_MICROS, MINUTE_MICROS, SECRET, Client, Stand, app_of, opened
from tests.gateway.execution.conftest import SET, TEAM
from tests.gateway.mcp.conftest import call, listed, refused

from web_router.constants import MCP_BROWSER_TOOLS
from web_router.exceptions import BrowserActionTimeoutError
from web_router.providers.base import AsyncBrowserHandle
from web_router.types import ExtractedDocument
from web_router.types_page import PageSnapshot, PageState, Screenshot
from web_router_gateway.execution import Grant

URL = "https://example.com/"
CDP_URL = f"wss://connect.steel.dev?apiKey={SECRET}&sessionId=steel-session-1"
ODD_NUMBERS = (float("nan"), float("inf"), 10**400)
LEAK = f"at {CDP_URL} of steel-session-1 with {SECRET}"
"""Text a page or an error could echo, with every value of the session that must stay inside."""


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """Every page action answered here, with :data:`LEAK` in its text; returns the actions asked for."""
    asked: list[tuple[str, dict[str, Any]]] = []
    answers: dict[str, Any] = {
        "goto": PageState(url=URL, title="Example", status_code=200),
        "snapshot": PageSnapshot(url=URL, tree=f'- button "Go" [ref=e1] {LEAK}'),
        "read": ExtractedDocument(url=URL, content=f"Hello {LEAK}", format="text"),
        "screenshot": Screenshot(png=b"\x89PNG", width=1, height=1, url=URL),
    }

    def answering(name: str) -> Any:
        async def act(self: AsyncBrowserHandle, *args: Any, **kwargs: Any) -> Any:
            asked.append((name, kwargs))
            return answers[name]

        return act

    async def times_out(self: AsyncBrowserHandle, **_: Any) -> Any:
        raise BrowserActionTimeoutError("steel", self.session_id, "click", LEAK)

    for name in answers:
        monkeypatch.setattr(AsyncBrowserHandle, name, answering(name))
    monkeypatch.setattr(AsyncBrowserHandle, "click", times_out)
    return asked


async def test_the_browser_tools_need_the_grant_and_a_gateway_that_offers_them(gateway: Client, stand: Stand) -> None:
    async with gateway() as client:
        assert await listed(client) == [*MCP_BROWSER_TOOLS, "fetch_raw"]
    for app in (app_of(stand, Grant(SET)), app_of(stand, offered=False)):
        async with gateway(app) as client:
            assert not set(MCP_BROWSER_TOOLS) & set(await listed(client))
            refused(await call(client, "browser_open", {}), "method_not_allowed")
            refused(await call(client, "browser_open", {}, idempotency_key="k"), "method_not_allowed")
    assert not stand.steel.opens


async def test_a_session_is_driven_read_and_charged_once_at_its_close(
    gateway: Client, stand: Stand, page: list[tuple[str, dict[str, Any]]]
) -> None:
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        went = await call(client, "browser_goto", {**session, "url": URL})
        looked = await call(client, "browser_snapshot", {**session, "max_chars": None})
        shot = await call(client, "browser_screenshot", session)
        read = await call(client, "browser_read", session)
        raw = await call(client, "fetch_raw", {"handle": read["structuredContent"]["handle"]})
        assert stand.holds() == [("held", None)]
        closed = await call(client, "browser_close", session)
    assert went["structuredContent"]["title"] == "Example"
    assert went["structuredContent"]["origin"] == "web page"
    assert "[ref=e1]" in looked["content"][1]["text"]
    assert shot["content"][1] == {"type": "image", "data": "iVBORw==", "mimeType": "image/png"}
    assert "Hello" in read["structuredContent"]["documents"][0]["content"] and "Hello" in raw["content"][0]["text"]
    assert closed["structuredContent"] == {**session, "state": "closed"}
    assert [name for name, _ in page] == ["goto", "snapshot", "screenshot", "read"]
    assert stand.holds() == [("settled", MINUTE_MICROS)] and len(stand.events()) == 1
    assert not stand.steel.running


async def test_a_close_the_vendor_does_not_confirm_says_what_it_cost(gateway: Client, stand: Stand) -> None:
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        stand.steel.release_status = 500
        closed = await call(client, "browser_close", session)
    assert "full price is charged" in closed["structuredContent"]["note"]
    assert stand.holds() == [("settled", FULL_MICROS)]


@pytest.mark.parametrize("enabled", [True, False])
async def test_a_key_reads_that_it_may_browse_only_where_sessions_are_on(
    gateway: Client, stand: Stand, enabled: bool
) -> None:
    async with gateway(app_of(stand, browser={"enabled": enabled})) as client:
        may_call = (await client.get("/v1/me")).json()["capabilities"]["methods"]
    assert may_call == (["browser"] if enabled else [])


async def test_no_answer_or_error_carries_the_sessions_secrets(gateway: Client, page: list[Any]) -> None:
    answers: list[Any] = []
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        for name, extra in {
            "browser_snapshot": {},
            "browser_read": {},
            "browser_click": {"ref": "e1"},
            "browser_goto": {"url": CDP_URL},
        }.items():
            answers.append(await call(client, name, {**session, **extra}))
        answers.append(await call(client, "fetch_raw", {"handle": answers[1]["structuredContent"]["handle"]}))
        refused(answers[2], "invalid_request")
        refused(answers[3], "invalid_request")
        answers.append(await call(client, "browser_close", session))
    text = json.dumps(answers)
    assert "Hello" in text and "[ref=e1]" in text
    for secret in (SECRET, "steel-session-1", "connect.steel.dev"):
        assert secret not in text


async def test_a_vendors_refusal_to_open_costs_nothing_and_quotes_nothing(gateway: Client, stand: Stand) -> None:
    stand.steel.open_status = 401
    async with gateway() as client:
        error = refused(await call(client, "browser_open", {}), "provider_error")
    assert "refused to open" in error["message"] and SECRET not in json.dumps(error)
    assert stand.holds() == [("settled", 0)]


@pytest.mark.parametrize(
    ("name", "arguments", "says"),
    [
        ("browser_open", {"provider": "local"}, "browser_open does not take provider"),
        ("browser_goto", {"session_id": "s"}, "'url'"),
        ("browser_goto", {"session_id": "s", "url": 5}, "type string"),
        ("browser_snapshot", {"session_id": "s", "max_chars": True}, "type integer"),
        ("browser_snapshot", {"session_id": "s", "max_chars": 10**400}, "type integer"),
        *(("browser_goto", {"session_id": "s", "url": URL, "timeout": odd}, "type number") for odd in ODD_NUMBERS),
        ("browser_click", {"session_id": "s", "script": "x"}, "browser_click does not take script"),
    ],
)
async def test_bad_arguments_are_refused_by_name(
    gateway: Client, stand: Stand, name: str, arguments: dict[str, Any], says: str
) -> None:
    async with gateway() as client:
        assert says in refused(await call(client, name, arguments), "invalid_request")["message"]
    assert not stand.steel.opens


@pytest.mark.parametrize(
    ("url", "says"),
    [("http://127.0.0.1:1/", "private-network address"), ("file:///etc/hosts", "do not open file: URLs")],
)
async def test_a_refused_address_names_no_setting_the_gateway_does_not_read(
    gateway: Client, page: list[Any], url: str, says: str
) -> None:
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        message = refused(await call(client, "browser_goto", {**session, "url": url}), "invalid_request")["message"]
        await call(client, "browser_close", session)
    assert says in message and "WEB_ROUTER" not in message and page == []


async def test_a_session_opens_acts_and_closes_while_its_teams_lane_is_full(
    gateway: Client, stand: Stand, page: list[Any]
) -> None:
    lanes = [{"id": "bulk", "sets": [{"set": SET}], "limits": {"rpm": 1}}]
    credentials = [{"id": "steel", "vendor": "steel", "values": {"api_key": "env:STEEL_API_KEY"}}]
    held = {"credentials": credentials, "credential_sets": [{"id": SET, "members": ["steel"]}]}
    app = app_of(
        stand,
        Grant(SET, methods=frozenset({"browser", "search"})),
        **held,
        lanes=lanes,
        teams=[{"id": TEAM, "lane": "bulk"}],
    )
    async with gateway(app) as client:
        await call(client, "search", {"query": "books"})  # no vendor here can search, yet it takes the lane's one call
        full = refused(await call(client, "search", {"query": "books"}), "rate_limited")
        assert full["details"]["scope"] == "lane"
        session = {"session_id": await opened(client)}
        for tool in ("browser_read", "browser_close"):
            answer = await call(client, tool, session)
            assert answer["isError"] is False, answer


async def test_actions_count_toward_the_keys_rate_but_a_close_always_runs(gateway: Client, page: list[Any]) -> None:
    async with gateway(limits={"key": {"rpm": 2}}) as client:
        session = {"session_id": await opened(client)}
        assert (await call(client, "browser_read", session))["isError"] is False
        refused(await call(client, "browser_read", session), "rate_limited")
        assert (await call(client, "browser_close", session))["isError"] is False
