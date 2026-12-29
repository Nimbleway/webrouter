"""Each attempt is held at the price of the request it sends, which a router's options may make dearer.

The estimate lists ``vendor-a`` at 0.001, but a ``deep`` search on it costs 0.003, so a router that asks for a
``deep`` search must hold 0.003 before anything is sent.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import datetime

import pytest
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import KEYS, PRICES, SET, Rig, new_id, search
from tests.gateway.execution.test_key_budgets import keyed, windows
from tests.gateway.isolation.accounts import config as backend_config
from tests.gateway.isolation.gateway_adapter import GatewayPool

from web_router import AsyncWebRouter
from web_router.routing import Attempt, PriceSnapshot, RouteDecision, price_snapshot
from web_router.routing.contract import Candidate
from web_router.routing.estimate import estimated
from web_router.routing.registry import register_router, unregister_router
from web_router.types import SearchRequest
from web_router_gateway.constants_providers import URL_POLICY
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant
from web_router_gateway.execution.attempt_holds import AttemptHolds
from web_router_gateway.execution.hold import Hold, plan_hold

DEEP = {**PRICES, ("search", "vendor-a", "deep"): 0.003, ("search", "vendor-b", "deep"): 0.004}
DEEP[("search", "vendor-a", "lite")] = 0.0005
LISTED = {"search:vendor-a": 1000, "search:vendor-b": 2000}


def deep_prices() -> PriceSnapshot:
    return PriceSnapshot(version="deep-prices", overrides=DEEP)


@pytest.fixture
def routed(rig: Rig, request: pytest.FixtureRequest) -> Iterator[Rig]:
    """The rig on a router an application registered, which sends every search at the depth the test names."""
    decision = RouteDecision(providers={"search": ["vendor-a"]}, params={"search": {"search_depth": request.param}})
    register_router("depth", lambda **_: lambda _request: decision)

    def build(keys: Mapping[str, str]) -> AsyncWebRouter:
        options = {"router": "depth", "url_policy": URL_POLICY}
        return AsyncWebRouter(provider_config=backend_config(keys), use_environment=False, **options)

    default, rig.pool = rig.pool, GatewayPool({SET: KEYS}, build).pool
    yield rig
    rig.pool.close()
    rig.pool = default
    unregister_router("depth")


@pytest.mark.parametrize(
    ("routed", "limit", "spent"),
    [("deep", 3500, 3000), ("deep", 1500, None), ("lite", 800, None)],
    ids=["deep within", "deep beyond", "lite held as listed"],
    indirect=["routed"],
)
async def test_a_router_that_asks_for_another_depth_holds_the_dearer_of_its_price_and_the_listed_one(
    routed: Rig, vendor: FakeVendor, limit: int, spent: int | None
) -> None:
    key = keyed(routed, limit, hard=True)  # vendor-a lists 0.001; deep costs 0.003, lite 0.0005
    vendor.script("vendor-a", "search", Step.ok(0.003))
    run = routed.executor(grants=lambda _: Grant(SET), prices=deep_prices).run(key, search("call"), request_id=new_id())
    if spent is not None:
        await run
    else:
        with pytest.raises(ExecutionError) as refused:
            await run
        assert refused.value.code is ExecutionCode.BUDGET_EXCEEDED
    assert len(vendor.ledger.calls) == (0 if spent is None else 1)
    assert windows(routed)[f"key:{key.kid}:day"] == (spent or 0, 0)


def sent(provider: str, **options: object) -> Attempt:
    return Attempt(tool="search", provider=provider, request=SearchRequest(query="q", **options))  # type: ignore[arg-type]


def holds(hold: Hold, reserved: list[tuple[str, int]]) -> AttemptHolds:
    def record(reservation_id: str, micros: int, now: datetime) -> None:
        reserved.append((reservation_id, micros))

    return AttemptHolds(hold, "rid", record, Grant(SET).admit, record)


@pytest.mark.parametrize(
    ("attempts", "held"),
    [
        ([sent("vendor-a", search_depth="deep")], [("rid", 3000)]),
        ([sent("vendor-a"), sent("vendor-b", search_depth="deep")], [("rid:1", 4000)]),
        ([sent("vendor-a")], []),
    ],
    ids=["first grown", "fallback", "as listed"],
)
def test_each_attempt_holds_the_price_of_what_it_sends(attempts: list[Attempt], held: list[tuple[str, int]]) -> None:
    reserved: list[tuple[str, int]] = []
    taken = holds(Hold(1000, None, LISTED), reserved)
    with price_snapshot(deep_prices()):
        assert all(taken.before(one) for one in attempts)
    assert reserved == held


def test_the_per_call_cap_counts_the_price_of_what_is_sent() -> None:
    reserved: list[tuple[str, int]] = []
    taken = holds(Hold(1000, None, LISTED, cap_micros=2500), reserved)
    with price_snapshot(deep_prices()):
        assert taken.could_run(sent("vendor-a")) and not taken.could_run(sent("vendor-a", search_depth="deep"))
        assert not taken.before(sent("vendor-a", search_depth="deep"))
    assert reserved == [] and taken.taken[0].attempt is None


@pytest.mark.parametrize(
    ("policy", "options", "held"),
    [
        ("deny", {"provider_options": {"tier": "x"}}, None),
        ("flat:0.0025", {"provider_options": {"tier": "x"}}, 2500),
        ("unmetered", {"provider_options": {"tier": "x"}}, 2000),
        ("deny", {}, 2000),
    ],
    ids=["unpriced deny", "unpriced flat", "unpriced unmetered", "cheaper than listed"],
)
def test_an_attempt_is_held_at_no_less_than_its_listed_price_and_as_the_policy_says_when_unpriced(
    policy: str, options: dict[str, object], held: int | None
) -> None:
    listed = Candidate(tool="search", provider="vendor-a", est_cost_usd=0.002)
    hold = plan_hold(estimated("search", [listed], 0.0, None), Grant(SET), policy)
    with price_snapshot(deep_prices()):  # vendor-a lists 0.001 here, below its 0.002 in the estimate
        assert hold.sent_price(sent("vendor-a", **options)) == held


def test_deny_passes_over_an_attempt_unpriced_as_sent_under_a_per_call_cap_holding_nothing() -> None:
    reserved: list[tuple[str, int]] = []
    taken = holds(Hold(1000, None, LISTED, cap_micros=5000, deny=True), reserved)
    with price_snapshot(deep_prices()):
        assert not taken.could_run(sent("vendor-a", provider_options={"tier": "x"}))
        assert not taken.before(sent("vendor-a", provider_options={"tier": "x"}))
    assert reserved == [] and taken.taken[0].attempt is None
