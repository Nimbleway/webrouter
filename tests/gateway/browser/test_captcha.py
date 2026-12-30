"""A session that solves CAPTCHAs: who is offered one, which vendor opens it, where it may go and what it costs."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from tests.gateway.browser.conftest import MAY_BROWSE, SECRET, Client, FakeSteel, Stand, app_of
from tests.gateway.execution.conftest import SET, TEAM
from tests.gateway.mcp.conftest import call, refused, rpc
from tests.providers.test_browserbase_browser import _Browserbase

from web_router.mcp.navigation import NavigationPolicy
from web_router.providers.base import AsyncBrowserHandle
from web_router.types_page import PageState
from web_router_gateway.config import GatewayConfig
from web_router_gateway.config.schema_browser import Captcha
from web_router_gateway.execution import Grant
from web_router_gateway.mcp.browser import properties

CAPTCHA = {"sites": ["example.com"], "session_usd": 0.05}
OFFERED = {"enabled": True, "captcha": CAPTCHA}
FEE_MICROS, MINUTE_MICROS, FULL_MICROS = 50_000, 1667, 16_667
"""The fee above, and one and ten minutes at Hyperbrowser's listed $0.00166667, each total rounded up."""
SOLVING = {"solve_captchas": True}


class FakeHyperbrowser(FakeSteel):
    """Hyperbrowser's session API over the same state. A request to Steel fails the test."""

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.hyperbrowser.ai" and request.headers["x-api-key"] == SECRET
        *_, session_id, action = request.url.path.split("/")
        if request.method == "POST":
            return await self._open(request)
        if request.method == "PUT" and action == "stop":
            if self.release_status == 200:
                self.running.discard(session_id)
            return httpx.Response(self.release_status, json={"success": self.release_status == 200})
        return httpx.Response(200, json={"id": action, "status": "active" if action in self.running else "closed"})

    async def _open(self, request: httpx.Request) -> httpx.Response:
        answer = await super()._open(request)
        if answer.status_code != 200:
            return answer
        return httpx.Response(200, json={"id": answer.json()["id"], "wsEndpoint": "wss://hyper.test/?token=t"})


@pytest.fixture
def steel() -> FakeSteel:
    return FakeHyperbrowser()


@pytest.fixture
def keys() -> dict[str, str]:
    return {"steel": SECRET, "hyperbrowser": SECRET}


@pytest.fixture(autouse=True)
def visited(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    went: list[str] = []

    async def goto(self: AsyncBrowserHandle, url: str, **_: Any) -> PageState:
        went.append(url)
        return PageState(url=url, title="Page", status_code=200)

    monkeypatch.setattr(AsyncBrowserHandle, "goto", goto)
    return went


async def open_arguments(client: httpx.AsyncClient) -> dict[str, Any]:
    tools = (await rpc(client, "tools/list"))["tools"]
    return next(tool for tool in tools if tool["name"] == "browser_open")["inputSchema"]["properties"]


async def test_solving_is_offered_with_its_price_and_sites_only_when_configured(gateway: Client, stand: Stand) -> None:
    async with gateway(browser=OFFERED) as client:
        ((name, takes),) = (await open_arguments(client)).items()
    assert (name, takes["type"]) == ("solve_captchas", "boolean")
    assert "$0.05" in takes["description"] and "example.com" in takes["description"]
    async with gateway() as client:
        assert await open_arguments(client) == {}
        message = refused(await call(client, "browser_open", SOLVING), "invalid_request")["message"]
    assert "does not take solve_captchas" in message and not stand.steel.opens


ROUTED = Grant(SET, methods=MAY_BROWSE.methods, profile="ranked", routing_refused=True)  # its profile cannot run


@pytest.mark.parametrize("grant", [MAY_BROWSE, ROUTED], ids=["no profile", "routing profile"])
async def test_a_solving_session_passes_steel_over_keeps_to_its_sites_and_pays_the_fee_once(
    gateway: Client, stand: Stand, visited: list[str], grant: Grant
) -> None:  # whatever the team's routing profile: a session names its vendor
    async with gateway(app_of(stand, grant, browser=OFFERED)) as client:
        opened = await call(client, "browser_open", SOLVING)
        session = {"session_id": opened["structuredContent"]["session_id"]}
        elsewhere = await call(client, "browser_goto", {**session, "url": "https://example.org/"})
        assert "only on example.com" in refused(elsewhere, "invalid_request")["message"]
        assert (await call(client, "browser_goto", {**session, "url": "https://shop.example.com/"}))["isError"] is False
        await call(client, "browser_close", session)
    assert [body["solveCaptchas"] for body in stand.steel.opens] == [True]
    assert visited == ["https://shop.example.com/"]
    assert stand.holds() == [("settled", MINUTE_MICROS + FEE_MICROS)]
    (event,) = stand.events()
    assert (event.selected_backend, event.estimated_micros) == ("hyperbrowser", FULL_MICROS + FEE_MICROS)


@pytest.mark.parametrize("arguments", [{}, {"solve_captchas": False}])
async def test_a_session_that_did_not_ask_solves_nothing_goes_anywhere_and_pays_no_fee(
    gateway: Client, stand: Stand, visited: list[str], arguments: dict[str, Any]
) -> None:
    async with gateway(browser={**OFFERED, "vendors": ["hyperbrowser"]}) as client:
        opened = await call(client, "browser_open", arguments)
        session = {"session_id": opened["structuredContent"]["session_id"]}
        await call(client, "browser_goto", {**session, "url": "https://example.org/"})
        await call(client, "browser_close", session)
    assert [body["solveCaptchas"] for body in stand.steel.opens] == [False]
    assert visited == ["https://example.org/"]
    assert stand.holds() == [("settled", MINUTE_MICROS)]


class FakeBrowserbase(_Browserbase):
    async def __call__(self, request: httpx.Request) -> httpx.Response:
        return super().__call__(request)


@pytest.mark.parametrize(("steel", "keys"), [(FakeBrowserbase(), {"browserbase": SECRET})])
async def test_browserbase_solves_too(gateway: Client, stand: Stand, steel: FakeBrowserbase) -> None:
    async with gateway(browser=OFFERED) as client:
        opened = await call(client, "browser_open", SOLVING)
        await call(client, "browser_close", {"session_id": opened["structuredContent"]["session_id"]})
    assert (steel.calls[0][2] or {})["browserSettings"] == {"solveCaptchas": True}
    assert stand.holds() == [("settled", 2000 + FEE_MICROS)]


async def test_steel_alone_is_refused_for_solving_with_nothing_held(gateway: Client, stand: Stand) -> None:
    async with gateway(browser={**OFFERED, "vendors": ["steel"]}) as client:
        message = refused(await call(client, "browser_open", SOLVING), "no_backend_configured")["message"]
    assert "without solve_captchas" in message
    assert not stand.steel.opens and stand.holds() == []


@pytest.mark.parametrize(("limit", "fits"), [(0.0666, False), (0.0667, True)])
async def test_the_fee_counts_against_the_budget_before_the_vendor_is_asked(
    gateway: Client, stand: Stand, limit: float, fits: bool
) -> None:
    team = {"id": TEAM, "budgets": [{"limit_usd": limit, "period": "day"}]}
    app = app_of(stand, browser=OFFERED, teams=[team])
    async with gateway(app) as client:
        opened = await call(client, "browser_open", SOLVING)
        assert opened["isError"] is not fits, json.dumps(opened)
        if fits:
            await call(client, "browser_close", {"session_id": opened["structuredContent"]["session_id"]})
    assert len(stand.steel.opens) == fits


@pytest.mark.parametrize(
    ("field", "status", "charged"), [("open_status", 401, 0), ("release_status", 500, FULL_MICROS + FEE_MICROS)]
)
async def test_a_refused_open_is_free_and_an_unconfirmed_end_costs_the_whole_hold(
    gateway: Client, stand: Stand, field: str, status: int, charged: int
) -> None:
    setattr(stand.steel, field, status)
    async with gateway(browser=OFFERED) as client:
        opened = await call(client, "browser_open", SOLVING)
        if not opened["isError"]:
            await call(client, "browser_close", {"session_id": opened["structuredContent"]["session_id"]})
    assert stand.holds() == [("settled", charged)]


@pytest.mark.parametrize(("price", "shown"), [(0.0000001, "$0.0000001 "), (100, "$100 ")])
def test_an_agent_reads_the_price_in_full(price: float, shown: str) -> None:
    captcha = Captcha.model_validate({**CAPTCHA, "session_usd": price})
    assert shown in properties("browser_open", captcha)["solve_captchas"]["description"]


@pytest.mark.parametrize(
    "captcha",
    [
        {"session_usd": 0.05},
        {"sites": ["example.com"]},
        {**CAPTCHA, "sites": []},
        {**CAPTCHA, "session_usd": 0},
        {**CAPTCHA, "sites": ["https://example.com"]},
    ],
)
def test_solving_needs_a_price_and_site_names(captcha: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate({"browser": {"captcha": captcha}})


def test_a_site_is_kept_as_the_browser_writes_it_and_opens_either_way() -> None:
    sites = Captcha.model_validate({**CAPTCHA, "sites": ["B\u00fccher.de", "Example.com", "*.example.org"]}).sites
    policy = NavigationPolicy(sites=sites)
    assert sites == ("xn--bcher-kva.de", "example.com", "example.org")
    assert not policy.refusal("https://b\u00fccher.de/") and not policy.refusal("https://xn--bcher-kva.de/")
    assert policy.refusal("https://buecher.de/") and policy.refusal("https://ex\u0430mple.com/")
