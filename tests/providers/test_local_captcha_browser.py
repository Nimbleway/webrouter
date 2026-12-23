"""``solve_captchas`` in a real Chromium, with a stand-in extension and no solver behind it."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from tests.providers.captcha_extension_helpers import KEY, extension, no_solver_environment
from web_router.exceptions import ConfigurationError
from web_router.providers import _local_captcha
from web_router.providers._local_cdp import CdpConnection
from web_router.providers._local_find import find_chromium
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

KEY_IN_USE = """(async () => {
  const text = await (await fetch(chrome.runtime.getURL("assets/config.js"))).text();
  return text.match(/apiKey: "(.*)"/)[1];
})()"""


def _chromium() -> str | None:
    try:
        return find_chromium()
    except ConfigurationError:
        return None


CHROMIUM = _chromium()

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(CHROMIUM is None, reason="no Chromium is installed"),
    pytest.mark.usefixtures("no_solver_environment"),
]


@pytest.fixture(autouse=True)
def _unchecked_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)


def _key_in_use(cdp_url: str) -> Any:
    """The key the stand-in extension would solve with, read in its own worker."""
    endpoint = urlsplit(cdp_url)
    assert endpoint.port is not None
    with CdpConnection(endpoint.port, endpoint.path) as cdp:
        for target in cdp.call("Target.getTargets")["targetInfos"]:
            if target["type"] == "service_worker":
                session = cdp.attach(target["targetId"])
                if cdp.evaluate("chrome.runtime.getManifest().version", session) == "1.17.2":
                    return cdp.evaluate(KEY_IN_USE, session)
    return None


@pytest.mark.parametrize("headless", [True, False])
def test_chromium_runs_the_staged_extension(headless: bool, extension: Path) -> None:
    provider = LocalBrowserProvider(
        executable_path=CHROMIUM, captcha_solver={"api_key": KEY, "extension_path": extension}
    )
    with provider.open(BrowserRequest(solve_captchas=True, headless=headless)) as browser:
        assert browser.session.raw is not None
        assert browser.session.raw["captcha_solver"] == {"name": "capsolver", "extension_version": "1.17.2"}
        assert _key_in_use(browser.cdp_url) == KEY


def test_a_running_chromium_survives_losing_the_extension_folder(extension: Path) -> None:
    provider = LocalBrowserProvider(
        executable_path=CHROMIUM, captcha_solver={"api_key": KEY, "extension_path": extension}
    )
    with provider.open(BrowserRequest(solve_captchas=True)) as browser:
        assert browser.session.raw is not None
        shutil.rmtree(Path(browser.session.raw["user_data_dir"]).parent / "extensions")
        endpoint = urlsplit(browser.cdp_url)
        assert endpoint.port is not None
        with CdpConnection(endpoint.port, endpoint.path) as cdp:
            page = cdp.call("Target.createTarget", {"url": "data:text/html,<title>still here</title>"})["targetId"]
            assert cdp.evaluate("document.readyState && 1 + 1", cdp.attach(page)) == 2
        assert browser.status() == "running"
