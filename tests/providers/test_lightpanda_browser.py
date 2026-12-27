"""The ``lightpanda`` browser provider: launching ``lightpanda serve``, reading its port, and stopping it.

A stand-in binary runs the real subprocess path offline: it logs the line ``serve`` prints once it listens, then
waits to be stopped, or behaves as ``FAKE_LIGHTPANDA`` says. The live test at the bottom runs the real binary and
skips without one.
"""

from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from web_router import WebRouter
from web_router._environment import environment
from web_router.constants_lightpanda import ENV_LIGHTPANDA_DISABLE_TELEMETRY, ENV_LIGHTPANDA_PATH
from web_router.exceptions import ConfigurationError, ProviderError, UnsupportedParameterError
from web_router.providers import local
from web_router.providers.lightpanda import LightpandaBrowserProvider, find_lightpanda, lightpanda_installed
from web_router.registry import configured_browser_providers
from web_router.types import BrowserRequest, Viewport

FAKE = """\
import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "calls.jsonl"), "a") as log:
    telemetry = os.environ.get("LIGHTPANDA_DISABLE_TELEMETRY")
    log.write(json.dumps({"argv": sys.argv[1:], "pid": os.getpid(), "telemetry_switch": telemetry}) + "\\n")
mode = os.environ.get("FAKE_LIGHTPANDA", "serve")
if mode == "exit":
    print("error: address already in use", flush=True)
    sys.exit(3)
while mode == "held" and not os.path.exists(os.path.join(here, "listen")):
    time.sleep(0.01)
if mode in ("serve", "held"):
    print('$level=note $msg="server running" address=127.0.0.1:4321 max_connections=16', flush=True)
time.sleep(60)
"""


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "bin" / "lightpanda"
    path.parent.mkdir()
    path.write_text(f"#!{sys.executable}\n{FAKE}")
    path.chmod(0o755)
    monkeypatch.setenv(ENV_LIGHTPANDA_PATH, str(path))
    return path


def _calls(fake: Path) -> list[dict[str, object]]:
    log = fake.parent / "calls.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def _alive(pid: object) -> bool:
    try:
        os.kill(int(str(pid)), 0)
    except OSError:
        return False
    return True


def _wait_gone(pid: object) -> bool:
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not _alive(pid)


def test_a_session_is_the_served_port_on_loopback_and_release_stops_the_server(fake: Path) -> None:
    provider = LightpandaBrowserProvider()
    with provider.open(BrowserRequest()) as browser:
        assert browser.cdp_url == "ws://127.0.0.1:4321/"
        assert browser.status() == "running"
        [call] = _calls(fake)
        assert call["argv"] == ["serve", "--host", "127.0.0.1", "--port", "0"]
        root = Path(str(provider._sessions[browser.session_id].root))
    assert browser.status() == "released"
    assert _wait_gone(call["pid"])
    assert not root.exists()


def test_a_session_ends_on_its_own_once_its_lifetime_runs_out(fake: Path) -> None:
    provider = LightpandaBrowserProvider()
    browser = provider.open(BrowserRequest(timeout=0.2))
    [call] = _calls(fake)
    assert _wait_gone(call["pid"])
    assert provider.status(browser.session_id) == "expired"


def test_close_stops_every_server_still_open(fake: Path) -> None:
    provider = LightpandaBrowserProvider()
    provider.open(BrowserRequest())
    provider.open(BrowserRequest())
    provider.close()
    assert all(_wait_gone(call["pid"]) for call in _calls(fake))


def test_a_server_still_starting_when_close_runs_is_stopped_by_its_own_open(
    fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_LIGHTPANDA", "held")
    monkeypatch.setattr(local, "LOCAL_BROWSER_STARTUP_TIMEOUT", 10.0)
    provider = LightpandaBrowserProvider()
    with ThreadPoolExecutor(max_workers=1) as pool:
        opening = pool.submit(provider.open, BrowserRequest())
        while not _calls(fake) and not opening.done():
            time.sleep(0.01)
        provider.close()
        (fake.parent / "listen").touch()
        with pytest.raises(ProviderError, match="closed while its browser was starting"):
            opening.result(timeout=10)
    assert _wait_gone(_calls(fake)[0]["pid"]) and provider._sessions == {}
    monkeypatch.setenv("FAKE_LIGHTPANDA", "serve")
    with provider.open(BrowserRequest()) as reopened:
        assert reopened.status() == "running"
    with pytest.raises(ProviderError, match="closed while its browser was starting"):
        provider._open(BrowserRequest(), 0)  # as an async open hands it over: the close count before its thread ran


@pytest.mark.parametrize(
    "request_",
    [
        BrowserRequest(headless=False),
        BrowserRequest(provider_options={"block-private-networks": True}),
        BrowserRequest(viewport=Viewport(width=800, height=600)),
        BrowserRequest(profile="work", persist_profile=True),
    ],
    ids=["headed", "provider_options", "viewport", "profile"],
)
def test_what_lightpanda_cannot_do_is_refused_before_anything_starts(fake: Path, request_: BrowserRequest) -> None:
    with pytest.raises(UnsupportedParameterError):
        LightpandaBrowserProvider().open(request_)
    assert _calls(fake) == []


def test_telemetry_is_off_in_the_server_and_this_process_is_left_alone(
    fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_LIGHTPANDA_DISABLE_TELEMETRY, raising=False)
    with LightpandaBrowserProvider().open(BrowserRequest()):
        [call] = _calls(fake)
        assert call["telemetry_switch"] == "true"
        assert ENV_LIGHTPANDA_DISABLE_TELEMETRY not in os.environ


def test_a_telemetry_value_the_caller_set_is_kept(fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_LIGHTPANDA_DISABLE_TELEMETRY, "mine")
    with LightpandaBrowserProvider().open(BrowserRequest()):
        [call] = _calls(fake)
        assert call["telemetry_switch"] == "mine"


def test_a_server_that_exits_before_listening_is_reported_with_its_output(
    fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_LIGHTPANDA", "exit")
    with pytest.raises(ProviderError, match=r"exited with code 3(.|\n)*address already in use"):
        LightpandaBrowserProvider().open(BrowserRequest())


def test_a_server_that_never_listens_is_stopped(fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_LIGHTPANDA", "silent")
    monkeypatch.setattr(local, "LOCAL_BROWSER_STARTUP_TIMEOUT", 0.3)
    with pytest.raises(ProviderError, match="still silent"):
        LightpandaBrowserProvider().open(BrowserRequest())
    [call] = _calls(fake)
    assert _wait_gone(call["pid"])


def test_a_named_path_that_is_not_an_executable_raises_rather_than_searching_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_LIGHTPANDA_PATH, str(tmp_path / "missing"))
    with pytest.raises(ConfigurationError, match=f"missing' from {ENV_LIGHTPANDA_PATH} is not an executable file"):
        find_lightpanda()
    with pytest.raises(ConfigurationError, match="also-missing' from executable_path is not an executable file"):
        find_lightpanda(str(tmp_path / "also-missing"))


def test_a_router_that_reads_no_environment_ignores_the_path_variable(
    fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "")
    with environment(False), pytest.raises(ConfigurationError, match="no `lightpanda` binary found"):
        find_lightpanda()
    assert find_lightpanda(str(fake)) == str(fake)


def test_with_no_binary_it_is_not_installed_and_not_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_LIGHTPANDA_PATH, raising=False)
    monkeypatch.setenv("PATH", "")
    with pytest.raises(ConfigurationError, match="no `lightpanda` binary found"):
        find_lightpanda()
    assert not lightpanda_installed()
    assert "lightpanda" not in configured_browser_providers()


def test_with_a_binary_it_is_listed_beside_local(fake: Path) -> None:
    assert {"lightpanda", "local"} <= set(configured_browser_providers())


@pytest.mark.integration
@pytest.mark.skipif(not lightpanda_installed(), reason="no lightpanda binary on PATH or in LIGHTPANDA_PATH")
def test_live_lightpanda_opens_drives_and_releases() -> None:
    pytest.importorskip("playwright")
    with WebRouter().open_browser("lightpanda") as browser:
        state = browser.goto("https://example.com/")
        assert state.title == "Example Domain"
        assert browser.snapshot().tree.strip()
        assert browser.screenshot().png
    assert browser.status() == "released"
