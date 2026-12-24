"""``up``'s listeners print the Gateway's own log lines, at the configured level, once each and with their level."""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest
from starlette.applications import Starlette

from web_router_gateway.config import GatewayConfig
from web_router_gateway.server.up import PACKAGE_LOGGER, _listener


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
