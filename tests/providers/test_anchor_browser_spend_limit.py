"""Anchor's credit limit: what a session opened under a cost cap is sent, and what one opened without it is not.

Anchor bills data on top of a session's minutes, so a cost cap that holds a price for the session has Anchor end
it there. Checked live on 2026-12-29, by ``test_anchor_browser_spend_limit_live.py``.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from web_router import prices
from web_router.constants import BROWSER_ENV_BY_PROVIDER, PROVIDER_ANCHOR
from web_router.mcp.budget import ConnectionBudget, browser_charged
from web_router.providers._spend_limit import spend_limit, spend_limits
from web_router.providers.anchor import AnchorBrowserProvider
from web_router.providers.auto_browser import AutoBrowserProvider
from web_router.routing import Budget, PriceSnapshot, price_snapshot
from web_router.types import BrowserRequest

OPENED = {"data": {"id": "9c0d1e2f", "cdp_url": "wss://connect.anchorbrowser.io?sessionId=9c0d1e2f"}}
TEN_MINUTES = 600.0


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The body of each session Anchor was asked to open, with no key set but Anchor's."""
    for variables in BROWSER_ENV_BY_PROVIDER.values():
        for variable in variables:
            monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv(BROWSER_ENV_BY_PROVIDER[PROVIDER_ANCHOR][0], "test-key")
    return []


def _provider(sent: list[dict[str, Any]]) -> AnchorBrowserProvider:
    def api(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            sent.append(json.loads(request.content))
        return httpx.Response(200, json=OPENED)

    return AnchorBrowserProvider(transport=httpx.MockTransport(api))


def test_a_session_no_cost_cap_holds_is_sent_no_credit_limit(sent: list[dict[str, Any]]) -> None:
    provider = _provider(sent)
    provider.open(BrowserRequest(timeout=TEN_MINUTES))
    with spend_limits({"steel": 0.02}):
        provider.open(BrowserRequest(timeout=TEN_MINUTES))

    assert [body["session"] for body in sent] == [{"timeout": {"max_duration": 10}}] * 2, "another backend's is not its"


def test_a_session_held_to_a_price_is_sent_it_as_its_credit_limit(sent: list[dict[str, Any]]) -> None:
    with spend_limits({"anchor": 0.05}):
        _provider(sent).open(BrowserRequest(timeout=TEN_MINUTES, idle_timeout=120))

    assert sent == [{"session": {"timeout": {"max_duration": 10, "idle_timeout": 2}, "credit_limit": 0.05}}]


async def test_a_browser_opened_under_the_mcp_budgets_cost_cap_ends_at_the_price_the_cap_holds_for_it(
    sent: list[dict[str, Any]],
) -> None:
    """The fee, and ten minutes of browser time and of the data a cost cap allows: what the list prices it at."""
    provider = _provider(sent)
    router: Any = SimpleNamespace(get_browser_provider=lambda name: provider)
    row = prices.price("anchor", "open_browser")
    assert row is not None and row.session_usd and row.allowance_usd and row.estimate_usd
    held = row.session_usd + 10 * (row.estimate_usd + row.allowance_usd)
    budget = ConnectionBudget(Budget(max_cost_usd=1.0))

    with budget.bound(), browser_charged(router, {"timeout": TEN_MINUTES}):
        await provider.aopen(BrowserRequest(timeout=TEN_MINUTES))
        assert budget.status()["reserved_usd"] == pytest.approx(held)
    with ConnectionBudget(Budget(time_limit_s=60.0)).bound(), browser_charged(router, {"timeout": TEN_MINUTES}):
        await provider.aopen(BrowserRequest(timeout=TEN_MINUTES))

    assert sent[0]["session"] == {"timeout": {"max_duration": 10}, "credit_limit": pytest.approx(held)}
    assert held == pytest.approx(0.0517, abs=1e-4)
    assert sent[1]["session"] == {"timeout": {"max_duration": 10}}, "a clock alone caps no spend"


@pytest.mark.usefixtures("sent")
@pytest.mark.parametrize(
    "options",
    [{}, {"headless": True}, {"viewport": {"width": 1024, "height": 768}}],
    ids=["no-option", "headless", "viewport"],
)
def test_an_auto_browser_open_that_anchor_may_serve_fits_a_cost_cap(options: dict[str, Any]) -> None:
    """Anchor's price was unknown, so a cost cap refused every ``auto`` open it was a member of.

    With ``headless`` or ``viewport`` that was an open ``local`` had served before Anchor mapped the two.
    """
    auto = AutoBrowserProvider()
    router: Any = SimpleNamespace(get_browser_provider=lambda name: auto)
    budget = ConnectionBudget(Budget(max_cost_usd=1.0))

    with budget.bound(), browser_charged(router, {"timeout": TEN_MINUTES, **options}):
        assert budget.status()["reserved_usd"] == pytest.approx(0.0517, abs=1e-4), "Anchor's: a local one is free"
        assert spend_limit(PROVIDER_ANCHOR) == pytest.approx(0.0517, abs=1e-4)


def test_your_own_price_of_a_minute_is_held_with_the_lists_fee_and_allowance_and_sent_as_the_limit(
    sent: list[dict[str, Any]],
) -> None:
    """A price snapshot overrides a price in the list's unit, a minute here. The hold and the limit follow it alike."""
    provider = _provider(sent)
    router: Any = SimpleNamespace(get_browser_provider=lambda name: provider)
    row = prices.price("anchor", "open_browser")
    assert row is not None and row.session_usd and row.allowance_usd
    own_minute = 0.002
    held = row.session_usd + 10 * (own_minute + row.allowance_usd)
    budget = ConnectionBudget(Budget(max_cost_usd=1.0))
    own_prices = PriceSnapshot(overrides={("open_browser", "anchor", None): own_minute})

    with price_snapshot(own_prices), budget.bound(), browser_charged(router, {"timeout": TEN_MINUTES}):
        provider.open(BrowserRequest(timeout=TEN_MINUTES))
        assert budget.status()["reserved_usd"] == pytest.approx(held)

    assert sent[0]["session"]["credit_limit"] == pytest.approx(held)
