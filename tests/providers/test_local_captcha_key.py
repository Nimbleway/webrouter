"""The solver's key is kept from its extension: which requests get it, and what happens when that cannot be done."""

from __future__ import annotations

import base64
import json
import logging
import threading
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from tests.providers.captcha_extension_helpers import (
    KEY,
    MANIFEST,
    extension,
    no_solver_environment,
    solver_devtools,
    solver_provider,
)
from tests.providers.fake_devtools import FakeDevTools
from tests.providers.local_browser_helpers import FakeProcess, eventually
from web_router.constants_captcha import EXTENSION_PLACEHOLDER_KEY
from web_router.exceptions import ProviderError
from web_router.providers import _local_captcha
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

launch = local_browser_helpers.launch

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
    _sent(devtools, "Target.setDiscoverTargets")
    before = len([name for name, _ in devtools.calls if name == "Fetch.continueRequest"])
    devtools.emit("Fetch.requestPaused", {"requestId": "R1", "request": request}, "0")
    return _sent(devtools, "Fetch.continueRequest", before + 1)[-1]


def test_a_request_to_the_solver_gets_the_key_as_it_leaves(devtools: FakeDevTools, extension: Path) -> None:
    body = {"clientKey": EXTENSION_PLACEHOLDER_KEY, "task": {"type": "T", "note": EXTENSION_PLACEHOLDER_KEY}}
    text = json.dumps(body).encode()
    with solver_provider(extension).open(SOLVE):
        assert _sent(devtools, "Fetch.enable") == [WATCHED]
        sent = _pause(devtools, {"postDataEntries": _entries(text[:20], text[20:])})
    assert sent["requestId"] == "R1"
    assert json.loads(base64.b64decode(sent["postData"])) == {**body, "clientKey": KEY}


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


def test_only_the_extensions_own_worker_is_attached_to_when_it_runs_again(
    devtools: FakeDevTools, extension: Path
) -> None:
    def created(target: str, url: str) -> None:
        devtools.emit(
            "Target.targetCreated", {"targetInfo": {"targetId": target, "type": "service_worker", "url": url}}
        )

    with solver_provider(extension).open(SOLVE):
        _sent(devtools, "Target.setDiscoverTargets")
        created("0", "chrome-extension://0/background.js")  # The one already attached to, listed again.
        created("site", "https://example.com/worker.js")
        created("other", "chrome-extension://01/background.js")
        created("again", "chrome-extension://0/background.js")
        attached = _sent(devtools, "Target.attachToTarget", 2)
        assert [params["targetId"] for params in attached] == ["0", "again"]
        devtools.emit("Target.attachedToTarget", {"sessionId": "S2"})
        assert _sent(devtools, "Fetch.enable", 2) == [WATCHED, WATCHED]


def test_a_browser_that_cannot_hold_requests_is_stopped(devtools: FakeDevTools, extension: Path) -> None:
    devtools.answers["Fetch.enable"] = {"error": {"code": -32601, "message": "'Fetch.enable' wasn't found"}}
    with pytest.raises(ProviderError, match="could not be kept from its extension") as raised:
        solver_provider(extension).open(SOLVE)
    assert FakeProcess.instances[-1].terminated
    assert KEY not in str(raised.value)


def _swapping() -> bool:
    return any(thread.name == "web-router-captcha-key" for thread in threading.enumerate())


def test_releasing_the_session_ends_the_connection_without_a_warning(
    devtools: FakeDevTools, extension: Path, caplog: pytest.LogCaptureFixture
) -> None:
    browser = solver_provider(extension).open(SOLVE)
    _sent(devtools, "Target.setDiscoverTargets")
    assert _swapping()
    browser.release()
    assert eventually(lambda: not _swapping())
    assert caplog.text == ""


def test_a_lost_connection_is_logged_without_the_key(
    devtools: FakeDevTools, extension: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="web_router")
    with solver_provider(extension).open(SOLVE):
        _sent(devtools, "Target.setDiscoverTargets")
        devtools.drop()
        assert eventually(lambda: "solves no more CAPTCHAs" in caplog.text)
    assert KEY not in caplog.text
