"""Which opens are refused, before the vendor is called and with nothing held, and what an allowed one sends."""

from __future__ import annotations

import asyncio
import gc
import threading
from typing import Any

import pytest
from tests.gateway.browser.conftest import MAY_BROWSE, MINUTE_MICROS, SECRET, Stand
from tests.gateway.execution.conftest import NARROW, SET, TEAM, WIDE

from web_router.mcp.browsers import BrowserToolError
from web_router_gateway.api import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.browser import meter
from web_router_gateway.browser import session as session_module
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant


async def refused(stand: Stand, code: ExecutionCode, grant: Grant = MAY_BROWSE, **sections: object) -> None:
    _, open_session = stand.browsers(grant, **sections)
    with pytest.raises(ExecutionError) as caught:
        await open_session()
    assert caught.value.code is code
    assert not stand.steel.opens
    assert stand.holds() == []


async def test_the_vendor_is_sent_the_time_limit_and_no_captcha_solving(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "SESSION_SECONDS", 540)  # not the library's own default
    _, open_session = stand.browsers()
    session = await open_session()
    assert stand.steel.opens == [{"timeout": 540_000, "solveCaptcha": False}]
    assert SECRET not in str(session.id) and "steel" not in str(session.id)
    await session.close()


async def test_a_key_needs_browsers_named_in_its_methods(stand: Stand) -> None:
    await refused(stand, ExecutionCode.METHOD_NOT_ALLOWED, Grant(SET))
    await refused(stand, ExecutionCode.METHOD_NOT_ALLOWED, Grant(SET, methods=frozenset({"search"})))


async def test_a_budget_without_room_for_the_longest_session_refuses_it(stand: Stand) -> None:
    budget = {"id": TEAM, "budgets": [{"limit_usd": 0.0166, "period": "day"}]}
    await refused(stand, ExecutionCode.BUDGET_EXCEEDED, teams=[budget])


async def test_a_cap_below_the_longest_session_refuses_it(stand: Stand) -> None:
    capped = Grant(SET, methods=MAY_BROWSE.methods, max_cost_micros=16666)
    await refused(stand, ExecutionCode.COST_CAP_EXCEEDED, capped)


async def test_a_vendor_with_no_listed_price_is_refused_whatever_the_unpriced_policy(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(meter, "PRICED_METHOD", "no-such-method")
    await refused(stand, ExecutionCode.UNPRICED_DENIED, policy={"default": {"unpriced": "unmetered"}})


async def test_a_team_whose_routing_profile_cannot_run_still_opens_a_session(stand: Stand) -> None:
    _, open_session = stand.browsers(Grant(SET, methods=MAY_BROWSE.methods, routing_refused=True))
    session = await open_session()  # a session names its vendor, so no routing decision is made for it
    assert len(stand.steel.opens) == 1
    await session.close()


@pytest.mark.parametrize("routing_refused", [False, True])
@pytest.mark.parametrize(("reached", "vendor"), [("browserbase", "steel"), ("browserbase", "browserbase")])
async def test_a_vendor_the_key_cannot_use_is_not_opened(
    stand: Stand, routing_refused: bool, reached: str, vendor: str
) -> None:  # one the key may not reach, or one the credential set (Steel's alone) holds no key for
    grant = Grant(SET, methods=MAY_BROWSE.methods, providers=frozenset({reached}), routing_refused=routing_refused)
    _, open_session = stand.browsers(grant, browser={"enabled": True, "vendors": [vendor]})
    with pytest.raises(ApiError) as caught:
        await open_session()
    assert caught.value.code is ApiCode.NO_BACKEND_CONFIGURED and "solve_captchas" not in caught.value.message
    assert not stand.steel.opens and stand.holds() == []


@pytest.mark.parametrize("leaver", ["caller", "gateway"])
async def test_a_session_ended_while_its_hold_was_taken_opens_nothing(
    stand: Stand, monkeypatch: pytest.MonkeyPatch, leaver: str
) -> None:
    table, open_session = stand.browsers()
    reserving, ended, reserve = threading.Event(), threading.Event(), meter.Meter.reserve
    unheard: list[dict[str, Any]] = []
    asyncio.get_running_loop().set_exception_handler(lambda _, context: unheard.append(context))

    def slow(*args: Any) -> None:
        reserving.set()
        ended.wait(5)
        reserve(*args)

    monkeypatch.setattr(meter.Meter, "reserve", slow)
    opening = asyncio.create_task(open_session())
    await asyncio.to_thread(reserving.wait, 5)
    if leaver == "caller":
        opening.cancel()
        await asyncio.wait([opening])
    closing = asyncio.create_task(table.aclose())
    await asyncio.sleep(0)  # so every session has been told to end
    ended.set()
    await closing
    with pytest.raises(asyncio.CancelledError if leaver == "caller" else ExecutionError):
        await opening
    assert not stand.steel.opens and stand.holds() == [("settled", 0)]
    del opening
    gc.collect()
    assert unheard == []  # asyncio reports a refusal nobody read


async def test_a_vendor_without_credentials_is_passed_over_for_the_next(stand: Stand) -> None:
    _, open_session = stand.browsers(browser={"enabled": True, "vendors": ["browserbase", "steel"]})
    await (await open_session()).close()
    assert len(stand.steel.opens) == 1


async def test_one_session_per_key_and_a_cap_over_all_keys(stand: Stand) -> None:
    table, open_session = stand.browsers(browser={"enabled": True, "max_sessions": 1})
    session = await open_session(WIDE)
    with pytest.raises(ApiError) as mine:
        await open_session(WIDE)
    with pytest.raises(ExecutionError) as other:
        await open_session(NARROW)
    assert str(session.id) in mine.value.message
    assert other.value.code is ExecutionCode.GATEWAY_BUSY and str(session.id) not in other.value.message
    assert len(stand.steel.opens) == 1
    await table.aclose()


async def test_another_keys_session_answers_as_an_unknown_one(stand: Stand) -> None:
    table, open_session = stand.browsers()
    session = await open_session(WIDE)
    assert table.find(WIDE, session.id) is session

    def refusal(principal: Principal, session_id: str) -> tuple[ApiCode, str]:
        with pytest.raises(ApiError) as caught:
            table.find(principal, session_id)
        return caught.value.code, caught.value.message

    unknown = refusal(NARROW, "browser_unknown")
    assert refusal(NARROW, session.id) == refusal(WIDE, "browser_unknown") == unknown
    assert str(session.id) not in unknown[1]
    await session.close()
    assert refusal(WIDE, session.id) == unknown


async def test_a_bad_private_network_setting_in_the_environment_does_not_stop_a_session(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WEB_ROUTER_MCP_PRIVATE_URLS", "true")  # the library takes only "on" and "off"
    _, open_session = stand.browsers()
    await (await open_session()).close()
    assert stand.holds() == [("settled", MINUTE_MICROS)]


@pytest.mark.parametrize("allowed", [False, True])
async def test_navigation_follows_the_gateways_private_network_rule_not_the_environment(
    stand: Stand, monkeypatch: pytest.MonkeyPatch, allowed: bool
) -> None:
    monkeypatch.setenv("WEB_ROUTER_MCP_PRIVATE_URLS", "off" if allowed else "on")  # the opposite of the Gateway's
    monkeypatch.setenv("WEB_ROUTER_MCP_ALLOW_FILE_URLS", "1")
    _, open_session = stand.browsers(policy={"default": {"allow_private_networks": allowed}})
    session = await open_session()
    session.pages.check_url(session.id, "browser_goto", "https://example.com/")
    refused_urls = ["file:///etc/passwd", *([] if allowed else ["http://10.0.0.1/"])]
    for url in refused_urls:
        with pytest.raises(BrowserToolError):
            session.pages.check_url(session.id, "browser_goto", url)
    if allowed:
        session.pages.check_url(session.id, "browser_goto", "http://10.0.0.1/")
    await session.close()
