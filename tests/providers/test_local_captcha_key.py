"""The solver's key is kept from its extension: which requests get it, and what happens when that cannot be done."""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from tests.providers.captcha_extension_helpers import (
    CAPSOLVER,
    KEY,
    MANIFEST,
    SITE,
    extension,
    no_solver_environment,
    solver_devtools,
    solver_provider,
)
from tests.providers.fake_devtools import FakeDevTools
from tests.providers.local_browser_helpers import FakeProcess, eventually
from web_router.constants_captcha import EXTENSION_PLACEHOLDER_KEY
from web_router.exceptions import ProviderError
from web_router.providers import _local_captcha, _local_cdp
from web_router.providers._local_captcha_key import KeySwap
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

launch = local_browser_helpers.launch
saved_profiles = local_browser_helpers.saved_profiles

pytestmark = pytest.mark.usefixtures("no_solver_environment")

SOLVE = BrowserRequest(solve_captchas=True)
WATCHED = {"patterns": [{"urlPattern": "https://api.capsolver.com/*"}]}


@pytest.fixture(autouse=True)
def _unchecked_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)


@pytest.fixture
def devtools(launch: Any) -> FakeDevTools:
    devtools = solver_devtools(MANIFEST)
    launch["port"] = devtools.port
    return devtools


def _sent(devtools: FakeDevTools, method: str, count: int = 1) -> list[dict[str, Any]]:
    """The parameters of each ``method`` call, once there are ``count``."""

    def calls() -> list[dict[str, Any]]:
        return [params for name, params in devtools.calls if name == method]

    assert eventually(lambda: len(calls()) >= count), devtools.calls
    return calls()


def _entries(*parts: bytes) -> list[dict[str, str]]:
    return [{"bytes": base64.b64encode(part).decode()} for part in parts]


def _pause(devtools: FakeDevTools, request: dict[str, Any]) -> dict[str, Any]:
    """What a request held for the solver's host is let go with."""
    before = len([name for name, _ in devtools.calls if name == "Fetch.continueRequest"])
    devtools.emit("Fetch.requestPaused", {"requestId": "R1", "request": request}, "0")
    return _sent(devtools, "Fetch.continueRequest", before + 1)[-1]


def test_a_request_to_the_solver_gets_the_key_as_it_leaves(devtools: FakeDevTools, extension: Path) -> None:
    body = {"clientKey": EXTENSION_PLACEHOLDER_KEY, "task": {"type": "T", "note": EXTENSION_PLACEHOLDER_KEY}}
    text = json.dumps(body).encode()
    with solver_provider(extension).open(SOLVE):
        assert _sent(devtools, "Fetch.enable") == [WATCHED]
        sent = _pause(devtools, {"postDataEntries": _entries(text[:20], text[20:])})
    assert sent["requestId"] == "R1" and devtools.sessions["Fetch.continueRequest"] == "0"
    assert json.loads(base64.b64decode(sent["postData"])) == {**body, "clientKey": KEY}


def test_the_key_is_still_added_once_the_time_to_connect_has_passed(
    devtools: FakeDevTools, extension: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_local_cdp, "LOCAL_CDP_TIMEOUT", 0.3)
    text = json.dumps({"clientKey": EXTENSION_PLACEHOLDER_KEY}).encode()
    with solver_provider(extension).open(SOLVE):
        time.sleep(0.4)
        assert "postData" in _pause(devtools, {"postDataEntries": _entries(text)})


def test_a_request_held_before_the_browser_confirms_is_let_go_with_the_key(
    devtools: FakeDevTools, extension: Path
) -> None:
    text = json.dumps({"clientKey": EXTENSION_PLACEHOLDER_KEY}).encode()

    def hold_then_confirm(message: dict[str, Any]) -> dict[str, Any]:
        paused = {"requestId": "R0", "request": {"postDataEntries": _entries(text)}}
        devtools.emit("Fetch.requestPaused", paused, message["sessionId"])
        return {"result": {}}

    devtools.answers["Fetch.enable"] = hold_then_confirm
    with solver_provider(extension).open(SOLVE):
        (sent,) = _sent(devtools, "Fetch.continueRequest")
    assert sent["requestId"] == "R0"
    assert json.loads(base64.b64decode(sent["postData"])) == {"clientKey": KEY}


@pytest.mark.parametrize(
    "request_",
    [
        {},
        {"postDataEntries": [{}]},
        {"postDataEntries": _entries(b"not json")},
        {"postDataEntries": _entries(b"[]")},
        {"postDataEntries": _entries(b"{}")},
        {"postDataEntries": _entries(b'{"clientKey": "another key"}')},
        {"postDataEntries": _entries(json.dumps({"note": EXTENSION_PLACEHOLDER_KEY}).encode())},
    ],
    ids=["no-body", "empty-part", "not-json", "a-list", "no-key", "another-key", "another-field"],
)
def test_any_other_request_leaves_as_it_was(request_: dict[str, Any], devtools: FakeDevTools, extension: Path) -> None:
    with solver_provider(extension).open(SOLVE):
        assert _pause(devtools, request_) == {"requestId": "R1"}


def test_a_request_that_cannot_be_read_ends_the_connection_and_holds_none(
    devtools: FakeDevTools, extension: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def too_deep(self: KeySwap, request: dict[str, Any]) -> dict[str, str]:
        raise RecursionError

    monkeypatch.setattr(KeySwap, "_with_key", too_deep)
    with solver_provider(extension).open(SOLVE):
        devtools.emit("Fetch.requestPaused", {"requestId": "R1", "request": {}}, "0")
        assert eventually(lambda: "RecursionError" in caplog.text and not _swapping())
        assert devtools.closed.wait(2)


def test_the_browser_does_not_inherit_the_key(
    devtools: FakeDevTools, extension: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, KEY)
    solver = {"sites": [SITE], "extension_path": extension}
    with LocalBrowserProvider(captcha_solver=solver).open(SOLVE):
        env = FakeProcess.instances[-1].env
    assert env is not None and KEY not in env.values()
    assert env == {name: value for name, value in os.environ.items() if name != CAPSOLVER.env_key}


def test_a_saved_profiles_browser_does_not_inherit_the_key_either(
    launch: Any, saved_profiles: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, KEY)
    with LocalBrowserProvider().open(BrowserRequest(profile="work", persist_profile=True)):
        assert KEY not in (FakeProcess.instances[-1].env or {}).values()


def test_a_browser_that_cannot_hold_requests_is_stopped(devtools: FakeDevTools, extension: Path) -> None:
    devtools.answers["Fetch.enable"] = {"error": {"code": -32601, "message": "'Fetch.enable' wasn't found"}}
    with pytest.raises(ProviderError, match="could not be kept from its extension") as raised:
        solver_provider(extension).open(SOLVE)
    assert FakeProcess.instances[-1].terminated and devtools.closed.wait(2)
    assert KEY not in str(raised.value)


def _swapping() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == "web-router-captcha-key"]


def test_releasing_the_session_ends_the_connection_without_a_warning(
    devtools: FakeDevTools, extension: Path, caplog: pytest.LogCaptureFixture
) -> None:
    browser = solver_provider(extension).open(SOLVE)
    assert _swapping() and all(thread.daemon for thread in _swapping())
    browser.release()
    assert eventually(lambda: not _swapping())
    assert caplog.text == ""


def test_a_lost_connection_is_logged_without_the_key(
    devtools: FakeDevTools, extension: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="web_router")
    with solver_provider(extension).open(SOLVE):
        devtools.drop()
        assert eventually(lambda: "solves no more CAPTCHAs" in caplog.text)
    assert KEY not in caplog.text
