"""``solve_captchas`` in a real Chromium, with a stand-in extension and no solver behind it.

The stand-in keeps its key the way CapSolver's extension v1.17.2 does: it copies the file into its storage the first
time it runs, and reads only the copy from then on.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from tests.providers import local_browser_helpers
from tests.providers.captcha_extension_helpers import KEY, extension, no_solver_environment
from web_router.constants import ENV_LOCAL_BROWSER_PATH
from web_router.exceptions import ConfigurationError
from web_router.providers import _local_captcha
from web_router.providers._local_cdp import CdpConnection
from web_router.providers._local_find import find_chromium
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

saved_profiles = local_browser_helpers.saved_profiles

KEY_IN_USE = """(async () => {
  const { defaultConfig } = await chrome.storage.local.get("defaultConfig");
  if (defaultConfig) return defaultConfig.apiKey;
  const text = await (await fetch(chrome.runtime.getURL("assets/config.js"))).text();
  const apiKey = text.match(/apiKey: "(.*)"/)[1];
  await chrome.storage.local.set({ defaultConfig: { apiKey } });
  return apiKey;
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


def test_a_saved_profile_uses_the_new_key(
    extension: Path, saved_profiles: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert CHROMIUM is not None
    monkeypatch.setenv(ENV_LOCAL_BROWSER_PATH, CHROMIUM)
    # The replaced home folder has no macOS keychain, and Chromium would ask the person at the screen for one.
    options = {"use-mock-keychain": True} if sys.platform == "darwin" else {}
    request = BrowserRequest(solve_captchas=True, profile="work", persist_profile=True, provider_options=options)
    for key in ("first-key", "second-key"):
        provider = LocalBrowserProvider(captcha_solver={"api_key": key, "extension_path": extension})
        with provider.open(request) as browser:
            assert _key_in_use(browser.cdp_url) == key
