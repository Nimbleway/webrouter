"""A routing profile's own secret that is missing or malformed is reported as the profile's, never as the vendors'."""

from __future__ import annotations

import logging
import traceback
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import select

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.api.conftest import CHAIN, HOLDS_A, Rig, config, keys
from tests.gateway.api.test_refusals import refusal
from tests.gateway.execution.conftest import SET, TEAM, search
from web_router import ConfigurationError
from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import ExecutionError, Executor
from web_router_gateway.providers import Route, gateway_pool
from web_router_gateway.requests import ClaimStore, RequestDigester
from web_router_gateway.storage.models import budget_reservations

VENDOR = {"VENDOR_A_KEY": keys(SET, 1)[CHAIN[0]]}
FREE = {"decision_cost_usd": 0}
SEARCH = {"route_tools": ["search"]}
REMOTE = {"url": "https://router.example.com/route", **FREE}
LLM = {"base_url": "https://llm.example.com/v1", "model": "m", **SEARCH, **FREE}
ROUTERS: dict[str, dict[str, Any]] = {
    "remote": REMOTE,
    "llm": LLM,
    "gemini": {**SEARCH, **FREE},
    "systemone": {"base_url": "https://decide.example.com", "model": "m", **SEARCH, **FREE},
    "fallback": {"routers": [{"name": "remote", **REMOTE}, {"name": "optimize_for", "optimize_for": "cost"}]},
}
CALLER_TOLD = "the secret of this call's routing profile is missing or not usable; nothing was sent"
UNREAD = "routing profile ranked cannot be used: the routing profile's secret cannot be read"
MALFORMED = "routing profile ranked cannot be used: the routing profile's secret is not usable as a key"
VENDOR_BLAMED = f"credential set {SET} cannot be used: check its credentials and secrets"

Built = Callable[..., tuple[GatewayConfig, Any]]


@pytest.fixture
def built(vendor: FakeVendor) -> Iterator[Built]:
    """``built(environ)``: a team on the profile ``ranked``, and the production pool reading ``environ``."""
    pools: list[Any] = []

    def build(environ: dict[str, str], router: str = "remote") -> tuple[GatewayConfig, Any]:
        profile = {"id": "ranked", "router": router, "options": {"optimize_for": "cost"}}
        if router in ROUTERS:
            profile |= {"options": ROUTERS[router], "secret": "env:DECIDER_KEY"}
        gateway = config(
            **HOLDS_A,
            routing={"external_routers": True, "profiles": [profile]},
            teams=[{"id": TEAM, "profile": "ranked"}],
        )
        pools.append(gateway_pool(gateway, environ))
        return gateway, pools[-1]

    yield build
    for pool in pools:
        pool.close()


@pytest.mark.parametrize(
    ("environ", "told", "logged"),
    [
        (VENDOR, CALLER_TOLD, UNREAD),
        ({**VENDOR, "DECIDER_KEY": " padded"}, CALLER_TOLD, UNREAD),
        ({**VENDOR, "DECIDER_KEY": "Bearer Zq9Xw7"}, CALLER_TOLD, MALFORMED),
        (
            {"DECIDER_KEY": "Zq9Xw7"},  # the control: a vendor's secret is at fault, and the profile's is fine
            "vendor credentials cannot be read; nothing was sent",
            VENDOR_BLAMED,
        ),
        (
            {"VENDOR_A_KEY": "Zq9\udce9Xw7", "DECIDER_KEY": "Zq9Xw7"},  # a byte that is not UTF-8 in a vendor's secret
            "vendor credentials cannot be read; nothing was sent",
            VENDOR_BLAMED,
        ),
    ],
    ids=["unset", "padded", "malformed", "vendor-unset", "vendor-not-utf8"],
)
async def test_the_answer_and_the_log_blame_the_secret_at_fault(
    rig: Rig,
    built: Built,
    vendor: FakeVendor,
    dns: list[str],
    caplog: pytest.LogCaptureFixture,
    environ: dict[str, str],
    told: str,
    logged: str,
) -> None:
    gateway, pool = built(environ)
    async with rig.client(rig.app(gateway, pool=pool, grants=None)) as client:
        error = refusal(await client.post("/v1/search", json={"query": "q"}), 503, "credentials_unavailable")

    assert error["message"] == told
    warned = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warned) == 1 and warned[0].startswith(logged)
    assert not vendor.ledger.calls and dns == []
    with rig.engine.connect() as connection:
        assert connection.execute(select(budget_reservations.c.id)).all() == []


@pytest.mark.parametrize(
    ("router", "secret"),
    [
        *((router, "Bearer Zq9Xw7") for router in ROUTERS),
        ("remote", "Zq9Xw7\u00e9"),
        ("remote", "Zq9\udce9Xw7"),  # a byte that is not UTF-8, as os.environ holds it
    ],
)
async def test_no_part_of_a_malformed_secret_is_shown(
    rig: Rig, built: Built, caplog: pytest.LogCaptureFixture, router: str, secret: str
) -> None:
    gateway, pool = built({**VENDOR, "DECIDER_KEY": secret}, router)
    executor = Executor(gateway, pool, rig.engine, ClaimStore(rig.engine, RequestDigester((b"test-master",))))
    team = Principal(Plane.DATA, "kid000000001", TEAM, None, None, frozenset())
    with caplog.at_level(logging.DEBUG), pytest.raises(ExecutionError) as refused:
        await executor.run(team, search("q"), request_id="r")

    assert refused.value.message == CALLER_TOLD
    shown = caplog.text + "".join(traceback.format_exception(refused.value))
    assert MALFORMED in shown and not [part for part in ("Zq9", "Xw7", "\u00e9", "udce9") if part in shown]


async def test_a_call_that_names_its_vendor_still_runs(rig: Rig, built: Built, vendor: FakeVendor) -> None:
    gateway, pool = built({**VENDOR, "DECIDER_KEY": "Bearer Zq9Xw7"})
    async with rig.client(rig.app(gateway, pool=pool, grants=None)) as client:
        served = await client.post("/v1/search", json={"query": "q", "vendor": CHAIN[0]})

    assert served.status_code == 200, served.text
    assert [call.provider for call in vendor.ledger.calls] == [CHAIN[0]]


@pytest.mark.parametrize("router", ["remote", "optimize_for"])  # one with a good secret, one with none
async def test_a_router_that_fails_for_another_reason_does_not_blame_a_secret(built: Built, router: str) -> None:
    def refuses(**_: Any) -> Any:
        raise ConfigurationError("the plan ended")

    _, pool = built({**VENDOR, "DECIDER_KEY": "Zq9Xw7"}, router)
    register_router(router, refuses)  # an application's own router, under a built-in's name
    try:
        with pytest.raises(ConfigurationError, match="the plan ended"):
            async with pool.lease_async(Route(SET, profile="ranked")):
                pass
    finally:
        unregister_router(router)


@pytest.mark.parametrize("error", [ConfigurationError, ValueError, TypeError])
async def test_a_router_that_quotes_a_malformed_key_does_not_show_it(
    rig: Rig, built: Built, caplog: pytest.LogCaptureFixture, error: type[Exception]
) -> None:
    def refuses(*, api_key: str, **_: Any) -> Any:
        raise error(f"{api_key} is not a key")

    gateway, pool = built({**VENDOR, "DECIDER_KEY": "Bearer Zq9Xw7"})
    executor = Executor(gateway, pool, rig.engine, ClaimStore(rig.engine, RequestDigester((b"test-master",))))
    team = Principal(Plane.DATA, "kid000000001", TEAM, None, None, frozenset())
    register_router("remote", refuses)
    try:
        with caplog.at_level(logging.DEBUG), pytest.raises(ExecutionError) as refused:
            await executor.run(team, search("q"), request_id="r")
    finally:
        unregister_router("remote")

    assert (refused.value.code, refused.value.message) == ("credentials_unavailable", CALLER_TOLD)
    shown = caplog.text + "".join(traceback.format_exception(refused.value))
    assert MALFORMED in shown and "Zq9Xw7" not in shown


@pytest.mark.parametrize(("secret", "status"), [("Zq9Xw7", 200), ("Bearer Zq9Xw7", 503)])
async def test_a_method_the_router_is_not_asked_about_needs_the_key_too(
    rig: Rig, built: Built, dns: list[str], monkeypatch: pytest.MonkeyPatch, secret: str, status: int
) -> None:
    monkeypatch.setitem(ROUTERS, "remote", {**REMOTE, **SEARCH})
    gateway, pool = built({**VENDOR, "DECIDER_KEY": secret})
    async with rig.client(rig.app(gateway, pool=pool, grants=None)) as client:
        answered = await client.post("/v1/answer", json={"query": "q"})

    assert answered.status_code == status, answered.text
    assert dns == []  # the decider is never asked
