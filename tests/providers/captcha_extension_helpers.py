"""A stand-in for CapSolver's extension: its layout and the settings around those that change, and none of its code."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from tests.providers.fake_devtools import FakeDevTools
from web_router.constants_captcha import SOLVER_EXTENSIONS
from web_router.providers._captcha_extension import ResolvedSolver, stage_extension
from web_router.providers.local import LocalBrowserProvider

CAPSOLVER = SOLVER_EXTENSIONS["capsolver"]
SITES_VARIABLE = CAPSOLVER.env_sites
KEY = "captcha-test-key"
CONFIG = """export const defaultConfig = {
  // API key
  apiKey: '',

  // Your Developer appId, Apply in dashboard's developer section
  appId: '',
  useCapsolver: true,
  enabledForRecaptchaV3: true,
  enabledForCloudflare: true,
  reCaptchaMode: 'click',
};
"""
MANIFEST = {
    "manifest_version": 3,
    "name": "Captcha Solver: Auto captcha solving service",
    "version": "1.17.2",
    "background": {"service_worker": "background.js"},
    "permissions": ["storage"],
    "host_permissions": ["*://*/*"],
    "content_scripts": [
        {"matches": ["http://*/*", "https://*/*"], "js": ["page.js"], "all_frames": True},
        {"matches": ["*://*.hcaptcha.com/captcha/*"], "js": ["frame.js"], "all_frames": True},
        {
            "matches": ["*://*.google.com/recaptcha/*", "*://recaptcha.net/recaptcha/*"],
            "js": ["frame.js"],
            "all_frames": True,
        },
        {"matches": ["<all_urls>"], "js": ["page.js"], "match_about_blank": True},
    ],
    "web_accessible_resources": [{"resources": ["*"], "matches": ["<all_urls>"]}],
}
SITE = "example.com"
STAGED = {**MANIFEST, "host_permissions": [f"*://{SITE}/*", "*://api.capsolver.com/*"]}
"""What the browser reports of ``MANIFEST`` once it is staged for ``SITE``."""

TEST_SITES_HERE: dict[str, Any] = {"host-resolver-rules": "MAP *.test 127.0.0.1"}
"""The switches that send a real browser to this machine for every ``.test`` site."""
if sys.platform == "darwin":
    TEST_SITES_HERE["use-mock-keychain"] = True  # Or macOS may ask for the login password, and pages wait for it.


@pytest.fixture
def extension(tmp_path: Path) -> Path:
    """An unpacked extension, as a caller would have it on disk."""
    folder = tmp_path / "vendor"
    (folder / "assets").mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(MANIFEST))
    for script in ("background.js", "frame.js"):
        (folder / script).write_text("")
    (folder / "page.js").write_text("document.documentElement.dataset.solver = 'on';")
    (folder / CAPSOLVER.config_file).write_text(CONFIG)
    return folder


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A new session's folder, empty."""
    folder = tmp_path / "session"
    folder.mkdir()
    return folder


@pytest.fixture
def no_solver_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """None of CapSolver's variables set, whatever this machine exports."""
    for name in (CAPSOLVER.env_key, CAPSOLVER.env_path, SITES_VARIABLE):
        monkeypatch.delenv(name, raising=False)


def stage(source: Path, root: Path, key: str = KEY) -> Path:
    """The extension in ``source``, staged under ``root`` with a test key and site."""
    return stage_extension(ResolvedSolver(CAPSOLVER, SecretStr(key), (SITE,), source), source, root)


def zipped(folder: Path, archive: Path) -> Path:
    """``folder`` as the vendor ships it: its files at the top of the archive."""
    with zipfile.ZipFile(archive, "w") as bundle:
        for file in sorted(folder.rglob("*")):
            bundle.write(file, file.relative_to(folder))
    return archive


def solver_devtools(*manifests: dict[str, Any] | None) -> FakeDevTools:
    """A browser running one extension worker per manifest, in that order."""

    def evaluate(message: dict[str, Any]) -> dict[str, Any]:
        return {"result": {"result": {"value": manifests[int(message["sessionId"])]}}}

    workers = [{"targetId": str(index), "type": "service_worker"} for index in range(len(manifests))]
    return FakeDevTools(
        {
            "Target.getTargets": {"result": {"targetInfos": [{"targetId": "P1", "type": "page"}, *workers]}},
            "Target.attachToTarget": lambda message: {"result": {"sessionId": message["params"]["targetId"]}},
            "Runtime.evaluate": evaluate,
            "Fetch.enable": {"result": {}},
            "Fetch.continueRequest": {"result": {}},
            "Browser.close": {"result": {}},
        }
    )


def solver_provider(folder: Path) -> LocalBrowserProvider:
    return LocalBrowserProvider(captcha_solver={"api_key": KEY, "sites": [SITE], "extension_path": folder})


def contents(folder: Path) -> dict[str, bytes | None]:
    """Every path under ``folder`` and what a file there holds."""
    found = sorted(folder.rglob("*"))
    return {str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None for path in found}
