"""A call no vendor can take is refused naming the option or the vendor at fault, and what to do about it."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.gateway.api.conftest import Holding, Rig
from tests.gateway.api.test_refusals import refusal
from web_router.exceptions import ProviderNotInstalledError, UnsupportedFormatError
from web_router_gateway.api.refusals import unserved
from web_router_gateway.api.registry import failure_of
from web_router_gateway.api.routes import error_response
from web_router_gateway.execution import Call, ExecutionCode, ExecutionError
from web_router_gateway.execution.constants import DECISION_BILLED
from web_router_gateway.mcp.results import refusal as refusal_of

SEARCH, PAGE = {"query": "q"}, {"urls": ["https://docs.example/a"]}


@pytest.mark.parametrize(
    ("method", "body", "reason", "says"),
    [
        ("search", {**SEARCH, "vendor": "exxa"}, "unknown_vendor", "check its spelling"),
        ("search", {**SEARCH, "vendor": "exa"}, "no_key", "ask its admin to add one"),
        ("answer", {**SEARCH, "vendor": "jina"}, "method_not_served", "does not serve answer"),
        ("extract", {**PAGE, "vendor": "liteparse"}, "never_run_here", "never runs liteparse"),
    ],
)
async def test_a_vendor_that_cannot_run_is_told_apart_with_its_next_step(
    rig: Rig, holding: Holding, method: str, body: dict[str, Any], reason: str, says: str
) -> None:
    async with rig.client(holding("nimble")) as client:
        error = refusal(await client.post(f"/v1/{method}", json=body), 422, "no_backend_configured")
    assert error["details"]["reason"] == reason and error["details"]["fields"] == ["vendor"]
    assert says in error["message"] and "leave vendor out" in error["message"]
    assert error["details"].get("vendor") == (None if reason == "unknown_vendor" else body["vendor"])
    assert "exxa" not in str(error), "a name the library does not know is never sent back"
    assert "provider" not in str(error)


async def test_live_data_which_needs_a_vendor_is_told_to_name_another(rig: Rig, holding: Holding) -> None:
    body = {"source": "books_pdp", "inputs": {}, "vendor": "apify"}
    async with rig.client(holding("nimble")) as client:
        error = refusal(await client.post("/v1/live_data", json=body), 422, "no_backend_configured")
    assert error["details"]["reason"] == "no_key" and error["message"].endswith("Name another vendor")


@pytest.mark.parametrize(
    ("path", "provider", "reason"),
    [
        ("", "exxa", "unknown_vendor"),
        ("/books_pdp", "exxa", "unknown_vendor"),
        ("", "apify", "no_key"),
        ("/books_pdp", "apify", "no_key"),
        ("", "exa", "method_not_served"),
    ],
)
async def test_the_live_data_catalogue_tells_them_apart_too(
    rig: Rig, holding: Holding, path: str, provider: str, reason: str
) -> None:
    async with rig.client(holding("nimble")) as client:
        response = await client.get(f"/v1/live_data/sources{path}", params={"vendor": provider})
    error = refusal(response, 422, "no_backend_configured")
    assert error["details"]["reason"] == reason and error["message"].endswith("Name another vendor")


def test_a_vendor_whose_package_is_missing_says_so() -> None:
    error = unserved(ProviderNotInstalledError("exa", "exa"), Call("search", SEARCH, "exa"))
    assert error.details["reason"] == "not_installed" and "ask its admin to install it" in error.message


@pytest.mark.parametrize("provider", ["nimble", "auto"])
async def test_an_option_the_vendor_does_not_take_is_named(rig: Rig, holding: Holding, provider: str) -> None:
    async with rig.client(holding("nimble")) as client:
        for field, value in {"effort": "low", "index": "people"}.items():
            body = {**SEARCH, "vendor": provider, "country": "US", field: value}
            error = refusal(await client.post("/v1/search", json=body), 400, "unsupported_parameter")
            assert error["details"]["fields"] == [field] and field in error["message"], error
            assert error["details"].get("vendor") == (None if provider == "auto" else provider)


LITE_WEEK = {"search_depth": "lite", "recency": "week"}
"""Each works on Nimble alone; together they are refused."""


async def test_every_option_at_fault_is_named_and_no_other(rig: Rig, holding: Holding) -> None:
    """A pair that clashes, and one option refused alone."""
    body = {**SEARCH, **LITE_WEEK, "country": "US", "effort": "low"}
    async with rig.client(holding("nimble")) as client:
        error = refusal(await client.post("/v1/search", json=body), 400, "unsupported_parameter")
    assert error["details"]["fields"] == ["effort", "recency", "search_depth"]


@pytest.mark.parametrize("provider", ["nimble", "auto"])
async def test_a_page_format_no_vendor_returns_is_named(rig: Rig, holding: Holding, provider: str) -> None:
    async with rig.client(holding("nimble")) as client:
        response = await client.post("/v1/extract", json={**PAGE, "format": "text", "vendor": provider})
    assert refusal(response, 400, "unsupported_parameter")["details"]["fields"] == ["format"]


def test_a_format_refused_at_run_time_is_named() -> None:
    error = unserved(UnsupportedFormatError("nimble", "text", ["html"]), Call("extract", PAGE, "nimble"))
    assert error.details == {"fields": ["format"], "vendor": "nimble"}


def test_an_unsupported_option_refused_after_a_billed_decision_says_so() -> None:
    (refused := UnsupportedFormatError("nimble", "text", ["html"])).add_note(DECISION_BILLED)
    told = failure_of(unserved(refused, Call("extract", PAGE, "nimble")))
    assert told.code == "unsupported_parameter" and "routing decision was billed" in told.message
    (unstored := ExecutionError(ExecutionCode.BUDGET_STORE_UNAVAILABLE)).add_note(DECISION_BILLED)
    assert not told.may_retry and not failure_of(unstored).may_retry, (
        "a billed call is never retryable, whatever its code"
    )
    rest = json.loads(error_response(unserved(refused, Call("extract", PAGE, "nimble")), "r1").body)
    mcp = json.loads(refusal_of(unserved(refused, Call("extract", PAGE, "nimble")), "r1").content[0].text)
    assert all("routing decision was billed" in body["error"]["message"] for body in (rest, mcp)), "REST and MCP"


async def test_an_option_with_no_known_price_or_over_the_cap_is_named(rig: Rig, holding: Holding) -> None:
    async with rig.client(holding("exa")) as client:
        unpriced = await client.post("/v1/search", json={**SEARCH, "max_results": 20, "country": "US"})
        assert refusal(unpriced, 422, "unpriced_denied")["details"]["fields"] == ["max_results"]
    async with rig.client(holding("tavily", max_cost_micros=10_000)) as client:
        dear = refusal(
            await client.post("/v1/search", json={**SEARCH, "search_depth": "deep"}), 402, "cost_cap_exceeded"
        )
        assert dear["details"]["fields"] == ["search_depth"] and "search_depth" in dear["message"]
    async with rig.client(holding("tavily", max_cost_micros=1)) as client:
        over = refusal(await client.post("/v1/search", json={**SEARCH, "country": "US"}), 402, "cost_cap_exceeded")
    assert "fields" not in over["details"] and "leave out" not in over["message"], (
        "no option helps a key whose cap is under every price"
    )
