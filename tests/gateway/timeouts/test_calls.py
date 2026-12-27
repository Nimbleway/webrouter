"""A slow vendor is cut off and the next one tried, over REST and MCP, and what was cut off is recorded and charged."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.isolation.accounts import CHAIN
from tests.gateway.timeouts.conftest import ARGUMENTS, LIMIT, Serve, limits
from web_router.registry import get_extract_provider_class
from web_router.routing import PriceSnapshot
from web_router.types import ExtractResponse
from web_router_gateway.execution import Grant

A, B = CHAIN
SLOW = Step.ok(0.001, delay_s=20)
"""Far past every limit here: a call that waited for it would take 20 seconds."""
LATE = Step.ok(0.001, delay_s=LIMIT * 2)
"""Past the vendor limit, well within the call's."""
CUT_OFF = (A, "failed", "HopTimeoutError")

planes = pytest.mark.parametrize("plane", ["rest", "mcp"])
methods = pytest.mark.parametrize("method", list(ARGUMENTS))


@planes
@methods
async def test_a_slow_first_vendor_gives_way_and_is_charged_its_estimate(
    served: Serve, vendor: FakeVendor, plane: str, method: str
) -> None:
    vendor.script(A, method, SLOW).script(B, method, Step.ok(0.002))
    async with served(limits()) as gateway:
        reply = await gateway.send(plane, method)
        assert (reply.provider, reply.code) == (B, None) and LIMIT <= reply.seconds < 10
        assert gateway.attempts() == [CUT_OFF, (B, "answered", None)]
        assert gateway.charged() == 1000 + 2000  # A's list price, which it never confirmed, and B's reported cost


@planes
@methods
async def test_a_slow_only_vendor_is_waited_for(served: Serve, vendor: FakeVendor, plane: str, method: str) -> None:
    vendor.script(A, method, LATE)
    async with served(limits(), vendors=(A,)) as gateway:
        assert (await gateway.send(plane, method)).provider == A
        assert gateway.attempts() == [(A, "answered", None)] and gateway.charged() == 1000


@planes
@methods
async def test_when_every_vendor_is_slow_the_call_ends_at_its_own_limit(
    served: Serve, vendor: FakeVendor, plane: str, method: str
) -> None:
    vendor.script(A, method, SLOW).script(B, method, SLOW)
    async with served(limits(call_seconds=1)) as gateway:
        reply = await gateway.send(plane, method)
        assert reply.code == "provider_error" and 1 <= reply.seconds < 10
        assert gateway.attempts() == [CUT_OFF, (B, "failed", "DeadlineExceededError")]
        assert gateway.charged() == 1000 + 2000


async def test_the_last_vendor_may_take_longer_than_the_vendor_limit(served: Serve, vendor: FakeVendor) -> None:
    vendor.script(A, "search", SLOW).script(B, "search", LATE)
    async with served(limits()) as gateway:
        assert (await gateway.send("rest", "search")).provider == B


async def test_each_method_has_its_own_limit(served: Serve, vendor: FakeVendor) -> None:
    for method in ARGUMENTS:
        vendor.script(A, method, LATE).script(B, method, Step.ok(0.002))
    timeouts = {"vendor_seconds": {"search": LIMIT, "extract": 10, "answer": 10}}
    async with served(timeouts) as gateway:
        assert [(await gateway.send("rest", method)).provider for method in ARGUMENTS] == [B, A, A]


@pytest.mark.parametrize(
    "grant",
    [
        Grant("shared", providers=frozenset({A})),
        Grant("shared", max_cost_micros=2500),  # A at 1000 leaves too little for B at 2000
    ],
    ids=["not granted", "over the per-call cap"],
)
async def test_a_vendor_whose_fallback_may_not_run_is_waited_for(
    served: Serve, vendor: FakeVendor, grant: Grant
) -> None:
    vendor.script(A, "search", LATE)
    async with served(limits(), grants=lambda _: grant) as gateway:
        assert (await gateway.send("rest", "search")).provider == A
        assert gateway.attempts() == [(A, "answered", None)]


async def test_a_named_vendor_is_held_to_the_call_limit_only(served: Serve, vendor: FakeVendor) -> None:
    vendor.script(A, "search", LATE, SLOW)
    async with served(limits(call_seconds=1)) as gateway:
        named = {"query": "q", "provider": A}
        assert (await gateway.client.post("/v1/search", json=named)).json()["provider"] == A
        assert (await gateway.client.post("/v1/search", json=named)).status_code == 502


async def test_a_live_data_run_outlasts_both_limits(served: Serve, vendor: FakeVendor) -> None:
    vendor.script(B, "live_data", Step.ok(0.002, delay_s=0.5))
    run: dict[str, Any] = {"source": "books_pdp", "inputs": {"isbn": "1"}, "provider": B}
    async with served(limits(call_seconds=0.2, seconds=0.1)) as gateway:
        assert (await gateway.client.post("/v1/live_data", json=run)).status_code == 200


async def test_a_vendor_cut_off_three_times_in_a_row_is_passed_over(served: Serve, vendor: FakeVendor) -> None:
    vendor.script(A, "search", *[SLOW] * 4).script(B, "search", *[Step.ok(0.002)] * 4)
    async with served(limits()) as gateway:
        assert [(await gateway.send("rest", "search")).provider for _ in range(4)] == [B] * 4
        assert gateway.attempts() == [CUT_OFF] * 3 + [(A, "failed", "cooling_down")] + [(B, "answered", None)] * 4
        assert gateway.charged() == 3 * 1000 + 4 * 2000  # nothing for the turn it was passed over


async def test_a_cut_off_vendor_with_no_known_price_is_charged_the_flat_one(served: Serve, vendor: FakeVendor) -> None:
    vendor.script(A, "search", SLOW).script(B, "search", Step.ok(0.002))
    flat = {"policy": {"default": {"unpriced": "flat:0.003"}}, "prices": lambda: PriceSnapshot(version="none")}
    async with served(limits(), **flat) as gateway:
        assert (await gateway.send("rest", "search")).provider == B
        assert gateway.charged() == 3000 + 2000


@pytest.mark.parametrize(
    ("max_cost", "attempts"),
    [(None, [(A, "answered", None), CUT_OFF]), (1500, [(A, "answered", None)])],
    ids=["cut off, then the general web", "no budget for a second try"],
)
async def test_an_only_vendor_is_cut_off_on_the_index_when_it_may_still_search_the_general_web(
    served: Serve, vendor: FakeVendor, max_cost: int | None, attempts: list[tuple[str, str, str | None]]
) -> None:
    vendor.script(A, "search", LATE, Step.ok(0.001))
    grant = Grant("shared", max_cost_micros=max_cost)
    async with served(limits(), vendors=(A,), grants=lambda _: grant) as gateway:
        assert (await gateway.client.post("/v1/search", json={"query": "q", "index": "news"})).status_code == 200
        assert gateway.attempts() == attempts


async def test_a_url_cut_off_beside_one_that_was_read_is_charged(
    served: Serve, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = get_extract_provider_class(A)
    answered = provider._aextract

    async def states_no_cost(self: Any, *args: Any) -> ExtractResponse:
        response = await answered(self, *args)
        return ExtractResponse(**{name: getattr(response, name) for name in ("provider", "documents", "raw")})

    monkeypatch.setattr(provider, "batches_urls", False)
    monkeypatch.setattr(provider, "_aextract", states_no_cost)
    vendor.script(A, "extract", Step.ok(), SLOW).script(B, "extract", Step.ok(0.002))
    urls = {"urls": ["https://docs.example/a", "https://docs.example/b"]}
    async with served(limits(), vendors=CHAIN) as gateway:
        assert len((await gateway.client.post("/v1/extract", json=urls)).json()["documents"]) == 2
        assert gateway.charged() == 2 * 1000 + 2000  # A's list price for both URLs, and B's


async def test_a_vendor_cut_off_on_the_index_still_answers_the_general_web(served: Serve, vendor: FakeVendor) -> None:
    vendor.script(A, "search", SLOW, Step.ok(0.002)).script(B, "search", SLOW)
    async with served(limits(), vendors=CHAIN) as gateway:
        body = (await gateway.client.post("/v1/search", json={"query": "q", "index": "news"})).json()
        assert body["provider"] == A


async def test_the_answer_carries_the_routing_decision_with_the_vendor_cut_off(
    served: Serve, vendor: FakeVendor
) -> None:
    vendor.script(A, "search", SLOW).script(B, "search", Step.ok(0.002))
    async with served(limits()) as gateway:
        body = (await gateway.client.post("/v1/search", json={"query": "q"})).json()
        assert "HopTimeoutError" in json.dumps(body["decision"])
