"""Over MCP the Gateway picks the vendor: it falls back, gives up a hint before a call, and never gives up a filter."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import text

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.api.conftest import CHAIN, PRICES, Holding, Rig
from tests.gateway.mcp.conftest import call, refused
from web_router.exceptions import ProviderError
from web_router.providers.nimble import NimbleProvider
from web_router.registry import get_provider_class
from web_router.registry_answer import get_answer_provider_class
from web_router.routing import PriceSnapshot
from web_router.types import SearchRequest, SearchResponse
from web_router_gateway.api.bodies import body_model
from web_router_gateway.execution.constants import HINTS
from web_router_gateway.mcp.options import NEVER_OFFERED, SAMPLES

CHOSEN = {**SAMPLES, "recency": "week", "index": "news", "safe_search": "strict"}
"""A value of each search and answer filter that asks for something."""
FILTERS = [
    (method, name)
    for method in ("search", "answer")
    for name, field in body_model(method).model_json_schema()["properties"].items()
    if name not in NEVER_OFFERED | HINTS and "anyOf" in field
]


@pytest.fixture
def without(monkeypatch: pytest.MonkeyPatch) -> Any:
    """``without(option, *vendors)``: the fakes named take no ``option`` on search or answer."""

    def limited(option: str, *vendors: str) -> None:
        for name in vendors:
            for fake in (get_provider_class(name), get_answer_provider_class(name)):
                monkeypatch.setattr(fake, "supported_parameters", fake.supported_parameters - {option})

    return limited


def deep_prices() -> PriceSnapshot:
    """The rig's prices, with the fakes' deep searches priced too."""
    deep = {("search", name, "deep"): 0.003 for name in CHAIN}
    return PriceSnapshot(version="test-prices-deep", overrides={**PRICES, **deep})


def sent_to(vendor: FakeVendor) -> list[str]:
    return [one.provider for one in vendor.ledger.calls]


async def test_a_failed_vendor_is_followed_by_the_next_and_only_metadata_names_it(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.fail(503))
    async with rig.client(rig.app()) as client:
        result = await call(client, "search", {"query": "q"})
    assert result["isError"] is False and sent_to(vendor) == ["vendor-a", "vendor-b"]
    assert result["_meta"]["webrouter/vendor"] == "vendor-b"
    for shown in (result["structuredContent"], json.loads(result["content"][0]["text"])):
        assert not {"provider", "vendor", "note"} & shown.keys() and "vendor-b" not in shown.values()


@pytest.mark.parametrize(
    ("field", "asked", "noted"),
    [
        ("provider", "exa", True),
        ("provider", 7, True),
        ("provider", "auto", False),
        ("provider", None, False),
        ("vendor", "exa", True),
    ],
)
async def test_a_vendor_an_agent_names_under_either_name_is_ignored_and_said_so(
    rig: Rig, vendor: FakeVendor, field: str, asked: object, noted: bool
) -> None:
    async with rig.client(rig.app()) as client:
        result = await call(client, "search", {"query": "q", field: asked})
    assert result["isError"] is False and sent_to(vendor) == ["vendor-a"]
    note = result["structuredContent"].get("note", "")
    assert (f"Ignored {field}: the Gateway picks the vendor" in note) is noted, note


async def test_both_names_at_once_are_named_in_one_note(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        result = await call(client, "search", {"query": "q", "provider": "exa", "vendor": "tavily"})
    assert result["isError"] is False and sent_to(vendor) == ["vendor-a"]
    assert result["structuredContent"]["note"].startswith("Ignored provider and vendor: the Gateway picks the vendor")


@pytest.mark.parametrize("field", ["mode", "provider_options", "vendor_options", "optimize_for", "profile", "prefer"])
async def test_any_other_vendor_setting_is_refused_by_name(rig: Rig, vendor: FakeVendor, field: str) -> None:
    async with rig.client(rig.app()) as client:
        error = refused(await call(client, "search", {"query": "q", field: "x"}), "unsupported_parameter")
    assert error["details"]["fields"] == [field] and field in error["message"] and not vendor.ledger.calls


@pytest.mark.parametrize(("hint", "value"), [("effort", "medium"), ("search_depth", "deep")])
async def test_a_hint_goes_to_a_vendor_that_takes_it_and_is_left_out_only_when_none_does(
    rig: Rig, vendor: FakeVendor, without: Any, hint: str, value: str
) -> None:
    arguments = {"query": "q", hint: value}
    async with rig.client(rig.app(prices=deep_prices)) as client:
        without(hint, "vendor-a")
        kept = await call(client, "search", arguments)
        without(hint, "vendor-b")
        dropped = await call(client, "search", arguments)
        rest = await client.post("/v1/search", json=arguments)
    assert sent_to(vendor) == ["vendor-b", "vendor-a"], "the second call runs in the usual order, without the hint"
    assert "note" not in kept["structuredContent"]
    assert dropped["structuredContent"]["note"].startswith(f"Ran without {hint}:")
    assert rest.status_code == 400 and rest.json()["error"]["details"]["fields"] == [hint], "REST drops nothing"


async def test_only_the_hint_at_fault_is_left_out(rig: Rig, vendor: FakeVendor, without: Any) -> None:
    without("search_depth", "vendor-a", "vendor-b")
    async with rig.client(rig.app(prices=deep_prices)) as client:
        result = await call(client, "search", {"query": "q", "effort": "medium", "search_depth": "deep"})
    assert "Ran without search_depth:" in result["structuredContent"]["note"]


async def test_both_hints_are_left_out_when_no_vendor_takes_either(rig: Rig, vendor: FakeVendor, without: Any) -> None:
    without("search_depth", "vendor-a", "vendor-b")
    without("effort", "vendor-a", "vendor-b")
    async with rig.client(rig.app(prices=deep_prices)) as client:
        result = await call(client, "search", {"query": "q", "effort": "medium", "search_depth": "deep"})
    assert "Ran without effort and search_depth:" in result["structuredContent"]["note"]


@pytest.mark.parametrize(("method", "name"), FILTERS)
async def test_a_filter_no_vendor_takes_is_refused_by_name_and_never_left_out(
    rig: Rig, vendor: FakeVendor, without: Any, method: str, name: str
) -> None:
    without(name, "vendor-a", "vendor-b")
    arguments = {"query": "q", name: CHOSEN[name], **({"effort": "low"} if method == "search" else {})}
    async with rig.client(rig.app()) as client:
        error = refused(await call(client, method, arguments), "unsupported_parameter")
    assert error["details"] == {"fields": [name]} and name in error["message"] and not vendor.ledger.calls


async def test_filters_only_split_between_vendors_are_all_named(rig: Rig, vendor: FakeVendor, without: Any) -> None:
    halves = {"vendor-a": ("country", "locale"), "vendor-b": ("recency", "include_domains")}
    for name, refused_here in halves.items():
        for option in refused_here:
            without(option, name)
    asked = {name: CHOSEN[name] for half in halves.values() for name in half}
    async with rig.client(rig.app()) as client:
        error = refused(await call(client, "search", {"query": "q", **asked}), "unsupported_parameter")
    assert error["details"]["fields"] == sorted(asked) and not vendor.ledger.calls


async def test_a_retry_key_is_for_the_call_as_asked_whatever_was_left_out(
    rig: Rig, vendor: FakeVendor, without: Any
) -> None:
    without("effort", "vendor-a", "vendor-b")
    async with rig.client(rig.app()) as client:
        first = await call(client, "search", {"query": "q", "effort": "low"}, idempotency_key="k")
        again = await call(client, "search", {"query": "q", "effort": "low"}, idempotency_key="k")
        other = await call(client, "search", {"query": "q", "effort": "max"}, idempotency_key="k")
    assert first["isError"] is False and len(vendor.ledger.calls) == 1
    refused(again, "already_completed")
    refused(other, "idempotency_conflict")


async def test_lite_with_recency_runs_at_normal_depth_and_holds_its_price(
    rig: Rig, holding: Holding, nimble_asked: list[SearchRequest]
) -> None:
    lite, recent = {"search_depth": "lite"}, {"recency": "week"}
    async with rig.client(holding("nimble")) as client:
        results = [await call(client, "search", {"query": "q", **more}) for more in (lite, recent, {**lite, **recent})]
    assert [(one.search_depth, one.recency) for one in nimble_asked] == [("lite", None), (None, "week"), (None, "week")]
    with rig.engine.connect() as connection:
        held = connection.execute(text("SELECT amount_micros FROM budget_reservations ORDER BY rowid")).scalars().all()
    cheap, normal, both = held
    assert cheap < normal == both, "the hold is the price of the request sent"
    assert ["note" in one["structuredContent"] for one in results] == [False, False, True]


async def test_an_index_the_vendor_could_not_search_is_said_not_to_have_been(
    rig: Rig, holding: Holding, nimble_asked: list[SearchRequest], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def general(self: NimbleProvider, request: SearchRequest) -> SearchResponse:
        if request.index is not None:
            raise ProviderError("nimble", "the index is down")
        return SearchResponse(provider="nimble", query=request.query)

    async with rig.client(holding("nimble")) as client:
        kept = await call(client, "search", {"query": "q", "index": "news"})
        monkeypatch.setattr(NimbleProvider, "_asearch", general)
        lost = await call(client, "search", {"query": "q", "index": "news", "provider": "exa"})
    assert kept["structuredContent"]["index"] == "news" and "note" not in kept["structuredContent"]
    note = lost["structuredContent"]["note"]
    assert "Ignored provider" in note and "general web" in note and "'news'" in note
