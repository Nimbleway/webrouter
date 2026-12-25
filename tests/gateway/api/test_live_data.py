"""``POST /v1/live_data``: one priced attempt and one matching charge, refused before any vendor call otherwise."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.live_data import BROKEN, GONE, MISSING, VENDOR_WORDS
from tests.gateway.api.conftest import PRICES, PRIVATE_NAME, SET, Rig, config, team_budget
from tests.gateway.api.test_refusals import refusal
from web_router.routing import PriceSnapshot
from web_router_gateway.api.constants import MAX_INPUT_DEPTH, MAX_INPUT_VALUES, MSG_UNKNOWN_SOURCE
from web_router_gateway.execution import Grant
from web_router_gateway.storage.models import attempt_events, spend_events

RUN = {"source": "books_pdp", "inputs": {"isbn": "9780140449136"}, "provider": "vendor-b"}


def recorded(rig: Rig) -> tuple[list[tuple[str, str, int]], list[tuple[str, str]]]:
    """Every settled charge as ``(method, backend, micros)``, and every attempt as ``(provider, outcome)``."""
    with rig.engine.connect() as connection:
        settled = select(spend_events.c.method, spend_events.c.selected_backend, spend_events.c.amount_micros)
        charges = [tuple(row) for row in connection.execute(settled.where(spend_events.c.kind == "settle"))]
        attempts = [
            tuple(row) for row in connection.execute(select(attempt_events.c.provider, attempt_events.c.outcome))
        ]
    return charges, attempts  # type: ignore[return-value]


async def test_a_priced_run_is_one_attempt_charged_its_list_price(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        response = await client.post("/v1/live_data", json=RUN)
    body = response.json()
    assert response.status_code == 200, body
    assert body["provider"] == "vendor-b" and body["data"] == {"title": "vendor-b"} and "raw" not in body
    assert Decimal(response.headers["x-webrouter-cost-usd"]) == Decimal("0.002")
    assert "x-webrouter-cost-source" not in response.headers
    assert [(call.provider, call.method) for call in vendor.ledger.calls] == [("vendor-b", "live_data")]
    assert recorded(rig) == ([("live_data", "vendor-b", 2000)], [("vendor-b", "answered")])


async def test_parallel_runs_are_each_charged_once(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        responses = await asyncio.gather(*(client.post("/v1/live_data", json=RUN) for _ in range(50)))
    assert {response.status_code for response in responses} == {200}
    charges, attempts = recorded(rig)
    assert len(vendor.ledger.calls) == len(charges) == len(attempts) == 50
    assert {micros for _, _, micros in charges} == {2000}


async def test_a_retry_with_the_same_key_is_not_run_or_charged_twice(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        first = await client.post("/v1/live_data", json=RUN, headers={"Idempotency-Key": "run-1"})
        again = await client.post("/v1/live_data", json=RUN, headers={"Idempotency-Key": "run-1"})
    assert first.status_code == 200
    refusal(again, 409, "already_completed")
    assert len(vendor.ledger.calls) == 1 and len(recorded(rig)[0]) == 1


async def test_a_backend_outside_the_grant_is_refused_before_any_vendor_call(rig: Rig, vendor: FakeVendor) -> None:
    app = rig.app(grants=lambda _: Grant(SET, providers=frozenset({"vendor-a"})))
    async with rig.client(app) as client:
        refusal(await client.post("/v1/live_data", json=RUN), 403, "vendor_not_allowed")
    assert not vendor.ledger.calls and recorded(rig) == ([], [])


@pytest.mark.parametrize("provider", [None, "auto", "AUTO", "live_data:vendor-b", "vendor-b:fast"])
async def test_a_run_must_name_its_backend(client: httpx.AsyncClient, vendor: FakeVendor, provider: str | None) -> None:
    body: dict[str, Any] = {key: value for key, value in RUN.items() if key != "provider"}
    if provider is not None:
        body["provider"] = provider
    error = refusal(await client.post("/v1/live_data", json=body), 400, "invalid_request")
    assert provider or {"field": "provider", "type": "missing"} in error["details"]["errors"]
    assert not vendor.ledger.calls


async def test_a_run_without_a_price_is_refused_under_deny(rig: Rig, vendor: FakeVendor) -> None:
    unpriced = {key: cost for key, cost in PRICES.items() if key[0] != "live_data"}
    app = rig.app(prices=lambda: PriceSnapshot(version="no-live-data", overrides=unpriced))
    async with rig.client(app) as client:
        refusal(await client.post("/v1/live_data", json=RUN), 422, "unpriced_denied")
    assert not vendor.ledger.calls


async def test_a_run_over_the_per_call_cap_is_not_sent(rig: Rig, vendor: FakeVendor) -> None:
    app = rig.app(grants=lambda _: Grant(SET, max_cost_micros=1500))
    async with rig.client(app) as client:
        refusal(await client.post("/v1/live_data", json=RUN), 402, "cost_cap_exceeded")
    assert not vendor.ledger.calls


@pytest.mark.parametrize(
    "inputs",
    [
        {"url": "HTTP://169.254.169.254/latest/meta-data/"},
        {"urls": ["https://docs.example/a", f"https://{PRIVATE_NAME}/x"]},
        {"start_urls": [{"url": "https://docs.example/a"}, {"url": "http://10.0.0.1/"}]},
        {"a": {"b": {"c": [["http://[::1]/"]]}}},
    ],
)
async def test_a_private_url_input_is_refused_before_any_backend(
    client: httpx.AsyncClient, vendor: FakeVendor, inputs: dict[str, Any]
) -> None:
    response = await client.post("/v1/live_data", json={**RUN, "inputs": inputs})
    refusal(response, 403, "private_address_denied")
    assert not vendor.ledger.calls


@pytest.mark.parametrize(
    "url",
    [
        "ftp://10.0.0.1/x",
        "FILE:///etc/passwd",
        "http:127.0.0.1/admin",
        "http:\\\\127.0.0.1/admin",
        "\x00 ht\ttp://127.0.0.1/",
        " h\nttp://169.254.169.254/",
        "ws://[::1]/",
        "//127.0.0.1/admin",
        "\\\\127.0.0.1\\admin",
        "/\\127.0.0.1/admin",
        " \\/127.0.0.1/admin",
        "http://example.com @10.0.0.1/",
        "see //example.com x@10.0.0.1/",
    ],
)
async def test_a_url_input_that_is_not_plain_http_is_refused(
    client: httpx.AsyncClient, vendor: FakeVendor, url: str
) -> None:
    for inputs in ({"targets": [url], "isbn": "isbn:123"}, {"by_url": {url: True}}):
        response = await client.post("/v1/live_data", json={**RUN, "inputs": inputs})
        assert response.status_code in (400, 403) and not vendor.ledger.calls


async def test_inputs_that_name_no_url_are_run(client: httpx.AsyncClient) -> None:
    inputs = {"isbn": "isbn:9780140449136", "lang": "en-US", "note": "see http", "path": "/books/1", "root": "/"}
    inputs["q"] = "how to type http:// in python, page:/2, see https://example.com"
    assert (await client.post("/v1/live_data", json={**RUN, "inputs": inputs})).status_code == 200


async def test_a_failed_run_is_metered_as_a_failed_search_is(rig: Rig, vendor: FakeVendor) -> None:
    """A sent attempt is charged its estimate, as every method's is, since the vendor may have billed it."""
    vendor.script("vendor-b", "live_data", Step.fail(503))
    async with rig.client(rig.app()) as client:
        refusal(await client.post("/v1/live_data", json=RUN), 502, "provider_error")
    assert recorded(rig) == ([("live_data", None, 2000)], [("vendor-b", "failed")])


def nested(depth: int) -> dict[str, Any]:
    return {"next": nested(depth - 1)} if depth else {"url": "https://docs.example/a"}


# Every value counts, the keys and the objects and lists that hold others too: here the inputs, its key and the list.
@pytest.mark.parametrize("inputs", [nested(MAX_INPUT_DEPTH), {"pages": list(range(MAX_INPUT_VALUES - 2))}])
async def test_inputs_too_deep_or_too_large_to_check_are_refused(
    client: httpx.AsyncClient, vendor: FakeVendor, inputs: dict[str, Any]
) -> None:
    refusal(await client.post("/v1/live_data", json={**RUN, "inputs": inputs}), 400, "invalid_request")
    assert not vendor.ledger.calls


async def test_inputs_at_the_limits_are_run(client: httpx.AsyncClient) -> None:
    for inputs in (nested(MAX_INPUT_DEPTH - 1), {"pages": list(range(MAX_INPUT_VALUES - 3))}):
        assert (await client.post("/v1/live_data", json={**RUN, "inputs": inputs})).status_code == 200


async def test_a_backends_own_words_never_reach_the_caller(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    response = await client.post("/v1/live_data", json={**RUN, "source": BROKEN, "include_raw": True})
    refusal(response, 502, "provider_error")
    assert VENDOR_WORDS not in response.text and len(vendor.ledger.calls) == 1


async def test_the_next_run_sees_the_budget_the_last_one_spent(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(config(**team_budget(0.003)))) as client:
        assert (await client.post("/v1/live_data", json=RUN)).status_code == 200
        refusal(await client.post("/v1/live_data", json=RUN), 402, "budget_exceeded")
    assert len(vendor.ledger.calls) == 1


async def test_a_source_the_backend_lacks_is_not_sent_or_charged(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        response = await client.post("/v1/live_data", json={**RUN, "source": MISSING})
    assert refusal(response, 400, "invalid_request")["message"] == MSG_UNKNOWN_SOURCE
    assert VENDOR_WORDS not in response.text and not vendor.ledger.calls and recorded(rig)[0] == []


async def test_a_source_the_backend_answers_it_lacks_is_settled_as_sent(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        refusal(await client.post("/v1/live_data", json={**RUN, "source": GONE}), 502, "provider_error")
    assert len(vendor.ledger.calls) == 1 and recorded(rig) == ([("live_data", None, 2000)], [("vendor-b", "failed")])


async def test_a_backend_not_configured_is_a_422(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    refusal(await client.post("/v1/live_data", json={**RUN, "provider": "nobody"}), 422, "no_backend_configured")
    assert not vendor.ledger.calls
