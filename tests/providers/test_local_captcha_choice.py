"""Which browser ``solve_captchas`` runs on: a Chromium, never Google Chrome, and ``local`` only when it is named."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from tests.providers.captcha_extension_helpers import (
    CAPSOLVER,
    KEY,
    MANIFEST,
    extension,
    no_solver_environment,
    solver_devtools,
    solver_provider,
)
from tests.providers.local_browser_helpers import FakeProcess
from web_router.constants import ENV_LOCAL_BROWSER_PATH
from web_router.exceptions import ConfigurationError, UnsupportedParameterError
from web_router.providers import _local_captcha, _local_find
from web_router.providers._local_find import find_chromium
from web_router.providers.auto_browser import AutoBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

launch = local_browser_helpers.launch
saved_profiles = local_browser_helpers.saved_profiles

pytestmark = pytest.mark.usefixtures("no_solver_environment")

SOLVE = BrowserRequest(solve_captchas=True)


@pytest.fixture(autouse=True)
def _unchecked_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)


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
    google: str,
    open_source: str,
    launch: Any,
    extension: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(ENV_LOCAL_BROWSER_PATH, raising=False)
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "ms-playwright"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    chrome, chromium = _program(tmp_path / google), _program(tmp_path / open_source)
    # Linux's are commands, looked up on PATH.
    listed = [path.removeprefix(str(tmp_path / "bin") + os.sep) for path in (chrome, chromium)]
    installed = listed[:1]
    monkeypatch.setattr(_local_find, "_INSTALLED", {_local_find.sys.platform: lambda: iter(installed)})

    with pytest.raises(ConfigurationError, match=r"Google Chrome ignores.*playwright install chromium"):
        solver_provider(extension).open(SOLVE)
    installed.append(listed[1])
    assert find_chromium() == chromium
    launch["port"] = solver_devtools(MANIFEST).port
    with solver_provider(extension).open(SOLVE):
        assert FakeProcess.instances[-1].command.count(chromium) == 1
    testing = _program(tmp_path / "ms-playwright/chromium-1200/chrome-linux64/chrome")
    assert find_chromium() == testing
    assert find_chromium(chrome) == chrome, "a path the caller names is theirs to choose"


# -- Only when named ---------------------------------------------------------


def test_auto_does_not_choose_local_to_solve_captchas(
    launch: Any, extension: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, KEY)
    monkeypatch.setenv(CAPSOLVER.env_path, str(extension))
    with pytest.raises(UnsupportedParameterError, match="local serves 'solve_captchas' only when it is named"):
        AutoBrowserProvider(chain=["local"]).open(SOLVE)
    assert FakeProcess.instances == []


def test_auto_opens_local_when_solving_is_turned_off(launch: Any) -> None:
    with AutoBrowserProvider(chain=["local"]).open(BrowserRequest(solve_captchas=False)) as browser:
        assert browser.session.provider == "local"
