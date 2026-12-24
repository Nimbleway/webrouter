"""``solve_captchas`` on ``local``: the key check, the command line, the load check and what ``auto`` does.

Nothing here reaches a solver or launches a browser: ``test_local_captcha_browser.py`` runs a real Chromium.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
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
from tests.providers.local_browser_helpers import FakeProcess
from web_router import CaptchaSolver, WebRouter
from web_router.constants import ENV_LOCAL_BROWSER_PATH
from web_router.constants_captcha import EXTENSION_PLACEHOLDER_KEY
from web_router.exceptions import ConfigurationError, ProviderError, UnsupportedParameterError
from web_router.providers import _local_captcha, _local_cdp, _local_find
from web_router.providers._local_find import find_chromium
from web_router.providers.auto_browser import AutoBrowserProvider
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

launch = local_browser_helpers.launch
saved_profiles = local_browser_helpers.saved_profiles

pytestmark = pytest.mark.usefixtures("no_solver_environment")

FUNDED = {"errorId": 0, "balance": 1.5, "packages": []}
BUILT_IN = {"name": "Gemini in Chrome", "version": "1.0", "background": {"service_worker": "background.js"}}
SOLVE = BrowserRequest(solve_captchas=True)

Balance = Callable[..., list[dict[str, Any]]]


@pytest.fixture
def balance(monkeypatch: pytest.MonkeyPatch) -> Balance:
    """Sets what the solver answers about the key, and returns the bodies it is sent. Funded unless set."""
    sent: list[dict[str, Any]] = []

    def answers(answer: dict[str, Any] | Exception, status: int = 200) -> list[dict[str, Any]]:
        def post(url: str, *, json: dict[str, Any], timeout: float) -> httpx.Response:
            sent.append(json)
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(status, json=answer)

        monkeypatch.setattr(_local_captcha.httpx, "post", post)
        return sent

    answers(FUNDED)
    return answers


def _switch(name: str) -> str:
    return next(arg for arg in FakeProcess.instances[-1].command if arg.startswith(f"--{name}=")).partition("=")[2]


# -- What is launched --------------------------------------------------------


def test_the_extension_is_loaded_and_reported(
    launch: Any, extension: Path, balance: Balance, caplog: pytest.LogCaptureFixture
) -> None:
    launch["port"] = solver_devtools(BUILT_IN, MANIFEST).port
    caplog.set_level(logging.INFO, logger="web_router")

    with solver_provider(extension).open(SOLVE) as browser:
        staged = _switch("load-extension")
        assert _switch("disable-extensions-except") == staged
        settings = (Path(staged) / CAPSOLVER.config_file).read_text()
        assert EXTENSION_PLACEHOLDER_KEY in settings and KEY not in settings
        assert "--headless=new" in FakeProcess.instances[-1].command
        assert browser.session.raw is not None
        assert browser.session.raw["captcha_solver"] == {"name": "capsolver", "extension_version": "1.17.2"}

    assert not Path(staged).exists()
    assert "CapSolver's extension 1.17.2" in caplog.text
    assert KEY not in caplog.text + json.dumps(browser.session.raw) + repr(browser)


@pytest.mark.parametrize("value", [False, None])
def test_nothing_is_loaded_or_checked_unless_asked(
    value: bool | None, launch: Any, extension: Path, balance: Balance
) -> None:
    sent = balance(FUNDED)
    with solver_provider(extension).open(BrowserRequest(solve_captchas=value)) as browser:
        assert not any(arg.startswith("--load-extension") for arg in FakeProcess.instances[-1].command)
        assert browser.session.raw is not None and "captcha_solver" not in browser.session.raw
    assert sent == []


@pytest.mark.parametrize(
    ("options", "loaded", "kept"),
    [
        ({"load-extension": "/a,/b"}, "/a,/b,", "/a,/b,"),
        ({"--Load-Extension=/a": True}, "/a,", "/a,"),
        ({"load-extension": "/a,/b", "disable-extensions-except": "/a"}, "/a,/b,", "/a,"),
    ],
)
def test_the_callers_own_extensions_stay_loaded(
    options: dict[str, Any], loaded: str, kept: str, launch: Any, extension: Path, balance: Balance
) -> None:
    launch["port"] = solver_devtools(MANIFEST).port
    with solver_provider(extension).open(BrowserRequest(solve_captchas=True, provider_options=options)):
        staged = str(Path(_switch("user-data-dir")).parent / "extensions" / "capsolver")
        assert _switch("load-extension") == loaded + staged
        assert _switch("disable-extensions-except") == kept + staged
        assert (
            sum(arg.lower().startswith(("--load-ext", "--disable-ext")) for arg in FakeProcess.instances[-1].command)
            == 2
        )


# -- The key is checked before a browser starts ------------------------------


@pytest.mark.parametrize(
    ("answer", "status", "reason"),
    [
        ({"errorId": 1, "errorCode": "ERROR_KEY_DOES_NOT_EXIST"}, 400, "ERROR_KEY_DOES_NOT_EXIST"),
        ({"errorId": 1, "errorCode": "ERROR_ZERO_BALANCE"}, 400, "ERROR_ZERO_BALANCE"),
        ({"errorId": 0, "balance": 0, "packages": []}, 200, "no balance and no package"),
    ],
)
def test_a_key_that_cannot_pay_opens_no_browser(
    answer: dict[str, Any], status: int, reason: str, launch: Any, extension: Path, balance: Balance
) -> None:
    sent = balance(answer, status)
    with pytest.raises(ConfigurationError, match=reason) as raised:
        solver_provider(extension).open(SOLVE)
    assert CAPSOLVER.env_key in str(raised.value)
    assert KEY not in str(raised.value)
    assert sent == [{"clientKey": KEY}]
    assert FakeProcess.instances == []


def test_a_balance_that_is_no_number_leaves_the_key_unchecked(
    launch: Any, extension: Path, balance: Balance, caplog: pytest.LogCaptureFixture
) -> None:
    balance({"errorId": 0, "balance": "NaN", "packages": []})
    launch["port"] = solver_devtools(MANIFEST).port
    with solver_provider(extension).open(SOLVE) as browser:
        assert browser.session_id
    assert "Could not check the CapSolver key" in caplog.text


def test_a_refused_key_says_so_when_the_environment_is_not_read(launch: Any, extension: Path, balance: Balance) -> None:
    balance({"errorId": 1, "errorCode": "ERROR_KEY_DENIED_ACCESS"}, 400)
    provider = solver_provider(extension)
    provider.reads_environment = False
    with pytest.raises(ConfigurationError, match="use_environment=False"):
        provider.open(SOLVE)


def test_a_package_pays_when_the_balance_is_zero(launch: Any, extension: Path, balance: Balance) -> None:
    balance({"errorId": 0, "balance": 0, "packages": [{"token": "secret-package-token"}]})
    launch["port"] = solver_devtools(MANIFEST).port
    with solver_provider(extension).open(SOLVE) as browser:
        assert browser.session_id


@pytest.mark.parametrize(
    "answer",
    [
        httpx.ConnectTimeout("no route"),
        {"errorId": 1, "errorCode": "ERROR_SERVICE_UNAVALIABLE"},
        {"packages": [{"token": "secret-package-token"}]},
    ],
    ids=["unreachable", "vendor-down", "unknown-answer"],
)
def test_a_check_with_no_verdict_warns_once_and_opens(
    answer: dict[str, Any] | Exception,
    launch: Any,
    extension: Path,
    balance: Balance,
    caplog: pytest.LogCaptureFixture,
) -> None:
    balance(answer)
    launch["port"] = solver_devtools(MANIFEST).port
    with solver_provider(extension).open(SOLVE):
        pass
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1 and "Could not check the CapSolver key" in warnings[0]
    assert KEY not in warnings[0] and "secret-package-token" not in warnings[0]


def test_a_solver_whose_answer_never_ends_cannot_hold_up_the_open(
    extension: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """One that sends a byte at a time never runs into httpx's own limit, which is on each read."""
    released = threading.Event()

    def post(*_: object, **__: object) -> httpx.Response:
        released.wait(10)
        return httpx.Response(200, json=FUNDED)

    monkeypatch.setattr(_local_captcha.httpx, "post", post)
    monkeypatch.setattr(_local_captcha, "BALANCE_TIMEOUT", 0.1)
    solver = CaptchaSolver(api_key=KEY, sites=(SITE,), extension_path=extension)
    started = time.monotonic()
    _local_captcha.check_key(_local_captcha.resolve_solver(solver))
    released.set()
    assert time.monotonic() - started < 5
    assert "Could not check the CapSolver key" in caplog.text


def test_a_missing_key_is_reported_before_anything_is_sent(launch: Any, extension: Path, balance: Balance) -> None:
    sent = balance(FUNDED)
    with pytest.raises(ConfigurationError, match=CAPSOLVER.env_key):
        LocalBrowserProvider(captcha_solver=CaptchaSolver(extension_path=extension)).open(SOLVE)
    assert sent == [] and FakeProcess.instances == []


def test_a_router_that_reads_no_environment_ignores_both_variables(
    launch: Any, extension: Path, balance: Balance, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, KEY)
    monkeypatch.setenv(CAPSOLVER.env_path, str(extension))
    sent = balance(FUNDED)
    with (
        WebRouter(use_environment=False) as router,
        pytest.raises(ConfigurationError, match="needs your CapSolver"),
    ):
        router.open_browser("local", solve_captchas=True)
    assert sent == [] and FakeProcess.instances == []


def test_a_proxy_httpx_cannot_use_leaves_the_key_unchecked(
    launch: Any, extension: Path, balance: Balance, caplog: pytest.LogCaptureFixture
) -> None:
    balance(ImportError("Using SOCKS proxy, but the 'socksio' package is not installed."))
    launch["port"] = solver_devtools(MANIFEST).port
    with solver_provider(extension).open(SOLVE):
        pass
    assert "Could not check the CapSolver key" in caplog.text


@pytest.mark.parametrize(("variable", "value"), [("SSL_CERT_FILE", "/nonexistent.pem"), ("HTTPS_PROXY", "http://a:b")])
def test_an_environment_httpx_cannot_use_leaves_the_key_unchecked(
    variable: str, value: str, extension: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")  # nothing listens there, so no request leaves
    monkeypatch.setenv(variable, value)
    solver = CaptchaSolver(api_key=KEY, sites=(SITE,), extension_path=extension)
    _local_captcha.check_key(_local_captcha.resolve_solver(solver))
    assert "Could not check the CapSolver key" in caplog.text


def test_a_wrong_setting_is_named_without_its_value() -> None:
    with pytest.raises(ConfigurationError, match="apikey") as raised:
        LocalBrowserProvider(captcha_solver={"apikey": KEY})
    assert KEY not in str(raised.value)
    assert raised.value.__cause__ is None and raised.value.__context__ is None


def test_a_key_given_as_the_whole_setting_is_refused_in_plain_words() -> None:
    with pytest.raises(ConfigurationError, match=r"settings: Input should be") as raised:
        LocalBrowserProvider(captcha_solver=KEY)  # type: ignore[arg-type]
    assert KEY not in str(raised.value)


# -- The extension has to be running -----------------------------------------


@pytest.mark.parametrize("fails", ["Target.attachToTarget", "Runtime.evaluate"])
def test_a_worker_that_stops_while_it_is_checked_is_passed_over(
    fails: str, launch: Any, extension: Path, balance: Balance
) -> None:
    devtools = solver_devtools(BUILT_IN, MANIFEST)
    answer = devtools.answers[fails]

    def gone(message: dict[str, Any]) -> dict[str, Any]:
        first = "0" in (message["params"].get("targetId"), message.get("sessionId"))
        return {"error": {"code": -32602, "message": "No target with given id found"}} if first else answer(message)

    devtools.answers[fails] = gone
    launch["port"] = devtools.port
    with solver_provider(extension).open(SOLVE) as browser:
        assert browser.session.raw["captcha_solver"]["name"] == "capsolver"


def test_a_worker_whose_session_dies_is_attached_to_again(
    launch: Any, extension: Path, balance: Balance, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_local_cdp, "LOCAL_CDP_TIMEOUT", 2)
    devtools = solver_devtools(MANIFEST)
    attached: list[str] = []

    def attach(message: dict[str, Any]) -> dict[str, Any]:
        attached.append(f"session {len(attached)}")
        return {"result": {"sessionId": attached[-1]}}

    def evaluate(message: dict[str, Any]) -> dict[str, Any]:
        if message["sessionId"] == "session 0":
            return {"error": {"code": -32001, "message": "Session with given id not found."}}
        return {"result": {"result": {"value": MANIFEST}}}

    devtools.answers |= {"Target.attachToTarget": attach, "Runtime.evaluate": evaluate}
    launch["port"] = devtools.port
    with solver_provider(extension).open(SOLVE) as browser:
        assert browser.session.raw["captcha_solver"]["name"] == "capsolver"


@pytest.mark.parametrize("workers", [(), (BUILT_IN,), ({**MANIFEST, "version": "1.0.0"},), (None,)])
def test_a_browser_without_the_staged_extension_is_stopped(
    workers: tuple[Any, ...], launch: Any, extension: Path, balance: Balance, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_local_cdp, "LOCAL_CDP_TIMEOUT", 0.3)
    launch["port"] = solver_devtools(*workers).port
    with pytest.raises(ProviderError, match=r"extension did not load.*playwright install chromium"):
        solver_provider(extension).open(SOLVE)
    assert FakeProcess.instances[-1].terminated


def test_a_translated_name_does_not_hide_the_extension(launch: Any, extension: Path, balance: Balance) -> None:
    (extension / "manifest.json").write_text(json.dumps({**MANIFEST, "name": "__MSG_extName__"}))
    launch["port"] = solver_devtools(BUILT_IN, MANIFEST).port
    with solver_provider(extension).open(SOLVE) as browser:
        assert browser.session_id


# -- Which browser -----------------------------------------------------------


def _program(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    path.chmod(0o755)
    return str(path)


@pytest.mark.parametrize(
    ("google", "open_source"),
    [
        ("Google Chrome.app/Contents/MacOS/Google Chrome", "Chromium.app/Contents/MacOS/Chromium"),
        ("bin/google-chrome", "bin/chromium"),
        ("bin/google-chrome-stable", "bin/chromium-browser"),
        ("Google/Chrome/Application/chrome.exe", "Chromium/Application/chrome.exe"),
    ],
    ids=["mac", "linux", "linux-stable", "windows"],
)
def test_chromium_is_taken_and_google_chrome_never(
    google: str, open_source: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_LOCAL_BROWSER_PATH, raising=False)
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "ms-playwright"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    chrome, chromium = _program(tmp_path / google), _program(tmp_path / open_source)
    # Linux's are commands, looked up on PATH.
    listed = [path.removeprefix(str(tmp_path / "bin") + os.sep) for path in (chrome, chromium)]
    installed = listed[:1]
    monkeypatch.setattr(_local_find, "_INSTALLED", {_local_find.sys.platform: lambda: iter(installed)})

    with pytest.raises(ConfigurationError, match="playwright install chromium"):
        find_chromium()
    installed.append(listed[1])
    assert find_chromium() == chromium
    testing = _program(tmp_path / "ms-playwright/chromium-1200/chrome-linux64/chrome")
    assert find_chromium() == testing
    assert find_chromium(chrome) == chrome, "a path the caller names is theirs to choose"


# -- Only when named ---------------------------------------------------------


def test_auto_does_not_choose_local_to_solve_captchas(
    launch: Any, extension: Path, balance: Balance, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, KEY)
    monkeypatch.setenv(CAPSOLVER.env_path, str(extension))
    with pytest.raises(UnsupportedParameterError, match="local serves 'solve_captchas' only when it is named"):
        AutoBrowserProvider(chain=["local"]).open(SOLVE)
    assert FakeProcess.instances == []


def test_auto_opens_local_when_solving_is_turned_off(launch: Any) -> None:
    with AutoBrowserProvider(chain=["local"]).open(BrowserRequest(solve_captchas=False)) as browser:
        assert browser.session.provider == "local"
