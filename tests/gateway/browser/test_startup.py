"""``up`` offers browser sessions only when gateway.yaml says so, and refuses vendors and rules it cannot honour."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from tests.gateway.browser.conftest import MINUTE_MICROS, Stand
from tests.gateway.storage.conftest import sqlite_target

from web_router_gateway.config import GatewayConfig
from web_router_gateway.providers import LoopCloser
from web_router_gateway.requests import RequestDigester
from web_router_gateway.server.data import DataPlane, open_data_plane


def plane(tmp_path: Path, enabled: bool) -> DataPlane:
    config = sqlite_target(tmp_path).config.model_copy(
        update={"browser": GatewayConfig.model_validate({"browser": {"enabled": enabled}}).browser}
    )
    return open_data_plane(config, create_engine("sqlite://"), RequestDigester((b"test-browser",)))


async def test_sessions_are_off_unless_enabled(tmp_path: Path) -> None:
    off, on = plane(tmp_path, False), plane(tmp_path, True)
    assert off.browsers is None and on.browsers is not None
    await off.aclose()
    await on.aclose()


async def test_closing_the_data_plane_ends_and_settles_an_open_session(stand: Stand) -> None:
    table, open_session = stand.browsers()
    await open_session()
    await DataPlane(table._config, stand.rig.pool, LoopCloser(), stand.rig.claims(), table).aclose()
    assert not stand.steel.running
    assert stand.holds() == [("settled", MINUTE_MICROS)]


@pytest.mark.parametrize("rule", ["deny", "allow"])
def test_a_domain_rule_no_session_would_follow_is_refused(rule: str) -> None:
    policy = {"default": {"domains": {rule: ["example.com"]}}}
    GatewayConfig.model_validate({"policy": policy})
    with pytest.raises(ValidationError, match=r"does not enforce policy\.default\.domains"):
        GatewayConfig.model_validate({"policy": policy, "browser": {"enabled": True}})


def test_a_browser_on_the_gateways_own_machine_cannot_be_named() -> None:
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate({"browser": {"vendors": ["steel", "local"]}})
