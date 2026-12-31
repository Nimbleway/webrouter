"""Anchor's CAPTCHA solver, and the proxy or profile it needs beside it.

Anchor's guide says the solver needs an active proxy or a browser profile. Checked live on 2026-12-29, by
``test_live_anchor_refuses_its_solver_alone_and_opens_it_beside_a_profile_or_a_proxy`` in
``test_anchor_browser_live.py``: with neither, the session call answers 400. With a profile's name alone the
session opens, and so does one whose proxy is switched on through ``provider_options``.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from web_router.constants import BROWSER_ENV_BY_PROVIDER, PROVIDER_ANCHOR, PROVIDER_STEEL
from web_router.exceptions import MissingParameterError
from web_router.providers.anchor import AnchorBrowserProvider
from web_router.providers.auto import AutoBrowserProvider
from web_router.types import BrowserRequest

KEY = "test-key"
OPENED = {"data": {"id": "9c0d1e2f", "cdp_url": "wss://connect.anchorbrowser.io?sessionId=9c0d1e2f"}}


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The body of each session Anchor was asked to open, with no key set but Anchor's."""
    for variables in BROWSER_ENV_BY_PROVIDER.values():
        for variable in variables:
            monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv(BROWSER_ENV_BY_PROVIDER[PROVIDER_ANCHOR][0], KEY)
    return []


def _provider(sent: list[dict[str, Any]]) -> AnchorBrowserProvider:
    def api(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            sent.append(json.loads(request.content))
        return httpx.Response(200, json=OPENED)

    return AnchorBrowserProvider(transport=httpx.MockTransport(api))


def test_the_solver_with_neither_a_proxy_nor_a_profile_is_refused_before_a_session_opens(
    sent: list[dict[str, Any]],
) -> None:
    """Anchor answers 400 for it, so the call stops here and names both options that would fix it."""
    with pytest.raises(MissingParameterError, match="solve_captchas=True") as caught:
        _provider(sent).open(BrowserRequest(solve_captchas=True))

    assert caught.value.parameters == ["proxy_country"]
    assert "Set proxy_country or profile" in str(caught.value), "a profile serves the solver as well as a proxy"
    assert sent == []


@pytest.mark.parametrize(
    "options",
    [
        {"session": {"proxy": {"active": True, "type": "custom", "server": "proxy.example:8080"}}},
        {"browser": {"profile": {"name": "work"}}},
    ],
    ids=["their-own-proxy", "a-profile"],
)
def test_the_solver_opens_beside_a_proxy_or_a_profile_set_through_provider_options(
    sent: list[dict[str, Any]], options: dict[str, Any]
) -> None:
    """Anchor's solver takes any active proxy, so one the caller configures there is its partner too."""
    _provider(sent).open(BrowserRequest(solve_captchas=True, provider_options=options))

    assert sent[0]["browser"]["captcha_solver"] == {"active": True}
    for section, fields in options.items():
        for field, value in fields.items():
            assert sent[0][section][field] == value, "the caller's own setting reaches Anchor as given"


@pytest.mark.parametrize(
    "options",
    [{"session": {"proxy": {"active": False}}}, {"session": None}, {"browser": {"profile": {"persist": True}}}],
    ids=["a-proxy-switched-off", "no-session", "a-profile-with-no-name"],
)
def test_the_solver_is_still_refused_when_provider_options_name_no_proxy_or_profile(
    sent: list[dict[str, Any]], options: dict[str, Any]
) -> None:
    with pytest.raises(MissingParameterError, match="solve_captchas=True"):
        _provider(sent).open(BrowserRequest(solve_captchas=True, provider_options=options))

    assert sent == []


def test_the_solver_beside_an_empty_profile_name_is_refused_as_the_solver_alone_is(sent: list[dict[str, Any]]) -> None:
    """An empty name identifies no profile, so it is not the partner Anchor's solver needs."""
    with pytest.raises(MissingParameterError, match="Set proxy_country or profile") as caught:
        _provider(sent).open(BrowserRequest(solve_captchas=True, profile=""))

    assert caught.value.parameters == ["proxy_country"]
    assert sent == []


def test_the_solver_and_stealth_with_no_proxy_are_told_to_set_the_proxy_both_need(sent: list[dict[str, Any]]) -> None:
    """A profile would serve the solver but not stealth, so the advice stays the shared one."""
    with pytest.raises(MissingParameterError, match="solve_captchas=True, stealth='low'") as caught:
        _provider(sent).open(BrowserRequest(solve_captchas=True, stealth="low"))

    assert caught.value.parameters == ["proxy_country"]
    assert "profile" not in str(caught.value) and sent == []


@pytest.mark.parametrize(
    ("fields", "solver"),
    [
        ({"solve_captchas": True, "proxy_country": "US"}, True),
        ({"solve_captchas": True, "profile": "work"}, True),
        ({"solve_captchas": False}, False),
    ],
    ids=["beside-a-proxy", "beside-a-profile", "switched-off"],
)
def test_the_solver_is_sent_beside_either_partner_and_switching_it_off_needs_none(
    sent: list[dict[str, Any]], fields: dict[str, Any], solver: bool
) -> None:
    with _provider(sent).open(BrowserRequest(**fields)):
        pass

    assert sent[0]["browser"]["captcha_solver"] == {"active": solver}


def test_auto_passes_anchor_over_for_the_solver_alone_and_opens_on_it_beside_a_proxy(
    sent: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(BROWSER_ENV_BY_PROVIDER[PROVIDER_STEEL][0], KEY)
    auto = AutoBrowserProvider()

    alone = [name for _, name in auto._eligible(BrowserRequest(solve_captchas=True))]
    beside_a_proxy = [name for _, name in auto._eligible(BrowserRequest(solve_captchas=True, proxy_country="US"))]

    assert alone == [PROVIDER_STEEL], "Anchor is first in the chain and is passed over; `local` solves only when named"
    assert beside_a_proxy == [PROVIDER_ANCHOR, PROVIDER_STEEL]


def test_auto_with_an_anchor_key_alone_names_the_proxy_the_solver_is_missing(sent: list[dict[str, Any]]) -> None:
    with pytest.raises(MissingParameterError, match="proxy_country") as caught:
        AutoBrowserProvider().open(BrowserRequest(solve_captchas=True))

    assert "anchor needs 'proxy_country' beside solve_captchas=True" in str(caught.value)
    assert sent == []
