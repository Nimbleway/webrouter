"""A call no vendor can take is refused naming the option or the vendor at fault, and what to do about it."""

from __future__ import annotations

from typing import Any

import pytest

from tests.gateway.api.conftest import Holding, Rig
from tests.gateway.api.test_refusals import refusal
from web_router.exceptions import ProviderNotInstalledError, UnsupportedFormatError
from web_router_gateway.api.refusals import unserved
from web_router_gateway.execution import Call

SEARCH, PAGE = {"query": "q"}, {"urls": ["https://docs.example/a"]}


@pytest.mark.parametrize(
    ("method", "body", "reason", "says"),
    [
        ("search", {**SEARCH, "provider": "exxa"}, "unknown_vendor", "check its spelling"),
        ("search", {**SEARCH, "provider": "exa"}, "no_key", "ask its admin to add one"),
        ("answer", {**SEARCH, "provider": "jina"}, "method_not_served", "does not serve answer"),
        ("extract", {**PAGE, "provider": "liteparse"}, "never_run_here", "never runs liteparse"),
    ],
)
async def test_a_vendor_that_cannot_run_is_told_apart_with_its_next_step(
    rig: Rig, holding: Holding, method: str, body: dict[str, Any], reason: str, says: str
) -> None:
    async with rig.client(holding("nimble")) as client:
        error = refusal(await client.post(f"/v1/{method}", json=body), 422, "no_backend_configured")
    assert error["details"]["reason"] == reason and error["details"]["fields"] == ["provider"]
    assert says in error["message"] and "leave provider out" in error["message"]
    assert error["details"].get("provider") == (None if reason == "unknown_vendor" else body["provider"])
    assert "exxa" not in str(error), "a name the library does not know is never sent back"


async def test_live_data_which_needs_a_vendor_is_told_to_name_another(rig: Rig, holding: Holding) -> None:
    body = {"source": "books_pdp", "inputs": {}, "provider": "apify"}
    async with rig.client(holding("nimble")) as client:
        error = refusal(await client.post("/v1/live_data", json=body), 422, "no_backend_configured")
    assert error["details"]["reason"] == "no_key" and error["message"].endswith("Name another vendor")


@pytest.mark.parametrize("path", ["", "/books_pdp"])
@pytest.mark.parametrize(
    ("provider", "reason"), [("exxa", "unknown_vendor"), ("apify", "no_key"), ("exa", "method_not_served")]
)
async def test_the_live_data_catalogue_tells_them_apart_too(
    rig: Rig, holding: Holding, path: str, provider: str, reason: str
) -> None:
    async with rig.client(holding("nimble")) as client:
        response = await client.get(f"/v1/live_data/sources{path}", params={"provider": provider})
    error = refusal(response, 422, "no_backend_configured")
    assert error["details"]["reason"] == reason and error["message"].endswith("Name another vendor")


def test_a_vendor_whose_package_is_missing_says_so() -> None:
    error = unserved(ProviderNotInstalledError("exa", "exa"), Call("search", SEARCH, "exa"))
    assert error.details["reason"] == "not_installed" and "ask its admin to install it" in error.message


@pytest.mark.parametrize("provider", ["nimble", "auto"])
async def test_an_option_the_vendor_does_not_take_is_named(rig: Rig, holding: Holding, provider: str) -> None:
    async with rig.client(holding("nimble")) as client:
        for field, value in {"effort": "low", "index": "people"}.items():
            body = {**SEARCH, "provider": provider, "country": "US", field: value}
            error = refusal(await client.post("/v1/search", json=body), 400, "unsupported_parameter")
            assert error["details"]["fields"] == [field] and field in error["message"], error
            assert error["details"].get("provider") == (None if provider == "auto" else provider)


LITE_WEEK = {"search_depth": "lite", "recency": "week"}
"""Each works on Nimble alone; together they are refused."""


@pytest.mark.parametrize(
    ("options", "at_fault"),
    [
        ({**LITE_WEEK, "country": "US"}, ["recency", "search_depth"]),
        ({**LITE_WEEK, "country": "US", "effort": "low"}, ["effort", "recency", "search_depth"]),
    ],
    ids=["a pair that clashes", "a pair, and one refused alone"],
)
async def test_every_option_at_fault_is_named_and_no_other(
    rig: Rig, holding: Holding, options: dict[str, Any], at_fault: list[str]
) -> None:
    async with rig.client(holding("nimble")) as client:
        error = refusal(await client.post("/v1/search", json={**SEARCH, **options}), 400, "unsupported_parameter")
    assert error["details"]["fields"] == at_fault


@pytest.mark.parametrize("provider", ["nimble", "auto"])
async def test_a_page_format_no_vendor_returns_is_named(rig: Rig, holding: Holding, provider: str) -> None:
    async with rig.client(holding("nimble")) as client:
        response = await client.post("/v1/extract", json={**PAGE, "format": "text", "provider": provider})
    assert refusal(response, 400, "unsupported_parameter")["details"]["fields"] == ["format"]


def test_a_format_refused_at_run_time_is_named() -> None:
    error = unserved(UnsupportedFormatError("nimble", "text", ["html"]), Call("extract", PAGE, "nimble"))
    assert error.details == {"fields": ["format"], "provider": "nimble"}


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


async def test_auto_with_no_vendor_for_the_method_says_an_admin_adds_one(rig: Rig, holding: Holding) -> None:
    async with rig.client(holding("nimble")) as client:
        error = refusal(await client.post("/v1/answer", json=SEARCH), 422, "no_backend_configured")
    assert "admin to add a key" in error["message"] and "allow this key" in error["message"]
