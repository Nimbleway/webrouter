"""``up``'s listeners print the Gateway's own log lines, at the configured level, once each and with their level.

Their request lines leave out the query string, and uvicorn's own debug lines are not printed.
"""

from __future__ import annotations

import base64
import logging
import signal
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from starlette.applications import Starlette

from tests.gateway.server.test_up import STARTUP_SECONDS, running_up
from web_router_gateway.config import GatewayConfig
from web_router_gateway.server.up import PACKAGE_LOGGER, _listener

HANDSHAKE = {
    "Connection": "Upgrade",
    "Upgrade": "websocket",
    "Sec-WebSocket-Version": "13",
    "Sec-WebSocket-Key": base64.b64encode(bytes(16)).decode(),
    "Authorization": "Bearer made-up",
}


@pytest.fixture(autouse=True)
def restored() -> Iterator[None]:
    """Put the Gateway's logger back as it was, so no other test sees ``up``'s handler."""
    ours = logging.getLogger(PACKAGE_LOGGER)
    handlers, level = ours.handlers[:], ours.level
    yield
    ours.handlers[:] = handlers
    ours.setLevel(level)


def served(level: str) -> None:
    """Build both of ``up``'s listeners, as it does, then log from a Gateway module."""
    config = GatewayConfig.model_validate({"logging": {"level": level}})
    _listener(Starlette(), config), _listener(Starlette(), config)
    logging.getLogger("web_router_gateway.execution.dispatch").info("a covered failure")
    logging.getLogger("web_router_gateway.auth.authenticate").info("a refused request")
    logging.getLogger("web_router_gateway.execution.dispatch").warning("a call no backend answered")
    logging.getLogger("web_router.providers._hop").warning("a library line naming a URL")  # not the Gateway's


@pytest.mark.parametrize(("level", "shown"), [("INFO", True), ("WARNING", False)])
def test_the_gateways_own_lines_follow_the_configured_level_once_each_with_their_level(
    capfd: pytest.CaptureFixture[str], level: str, shown: bool
) -> None:
    served(level)
    lines = capfd.readouterr().err.splitlines()
    info = ["INFO:     a covered failure", "INFO:     a refused request"] if shown else []
    assert [line for line in lines if "covered" in line or "refused" in line] == info
    assert [line for line in lines if "no backend" in line] == ["WARNING:  a call no backend answered"]
    assert not [line for line in lines if "library line" in line and line.startswith("WARNING:")]


def test_debug_prints_the_gateways_own_debug_lines(capfd: pytest.CaptureFixture[str]) -> None:
    served("DEBUG")
    logging.getLogger("web_router_gateway.execution.dispatch").debug("a detail")
    assert "DEBUG:    a detail" in capfd.readouterr().err.splitlines()


def test_debug_prints_no_uvicorn_debug_lines_on_either_listener(tmp_path: Path) -> None:
    with running_up(tmp_path / "data", WEB_ROUTER_GATEWAY_LOG_LEVEL="DEBUG") as (env, process):
        for variable in ("WEB_ROUTER_GATEWAY_PORT", "WEB_ROUTER_GATEWAY_ADMIN_PORT"):
            httpx.get(f"http://127.0.0.1:{env[variable]}/socket", headers=HANDSHAKE)
        process.send_signal(signal.SIGTERM)
        out, err = process.communicate(timeout=STARTUP_SECONDS)
    assert (out + err).count('"WebSocket /socket" 403') == 2
    assert "DEBUG:" not in out + err
    assert "made-up" not in out + err


def test_request_lines_leave_out_the_query_string_on_both_listeners(tmp_path: Path) -> None:
    with running_up(tmp_path / "data") as (env, process):
        for variable in ("WEB_ROUTER_GATEWAY_PORT", "WEB_ROUTER_GATEWAY_ADMIN_PORT"):
            url = f"http://127.0.0.1:{env[variable]}"
            httpx.get(f"{url}/healthz?team=growth")
            httpx.get(f"{url}/no-such-route?team=growth")
            httpx.get(f"{url}/socket?team=growth", headers=HANDSHAKE)
            with httpx.Client(proxy=url) as proxied:  # its request line holds a whole URL
                proxied.get("http://gateway.test/by-proxy?team=growth")
        process.send_signal(signal.SIGTERM)
        out, err = process.communicate(timeout=STARTUP_SECONDS)
    lines = [line for line in (out + err).splitlines() if '"GET ' in line or '"WebSocket ' in line]
    for path in ("/healthz", "/no-such-route", "/socket", "/by-proxy"):
        assert len([line for line in lines if f"{path} " in line or f'{path}"' in line]) == 2, lines
    assert "growth" not in out + err
