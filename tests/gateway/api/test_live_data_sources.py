"""The live data catalogue over REST: the grant is checked before any backend is asked, nothing is billed."""

from __future__ import annotations

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.live_data import SOURCE
from tests.gateway.api.conftest import SET, Rig, config
from tests.gateway.api.test_live_data import recorded
from tests.gateway.api.test_refusals import refusal
from web_router_gateway.execution import Grant

PAGE = "/v1/live_data/sources"
ONE = f"{PAGE}/{SOURCE}"


async def test_a_page_lists_the_named_backends_sources_without_raw(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        response = await client.get(PAGE, params={"provider": "vendor-a", "limit": "5", "offset": "2"})
    body = response.json()
    assert response.status_code == 200, body
    assert [source["name"] for source in body["sources"]] == [SOURCE] and body["provider"] == "vendor-a"
    assert "raw" not in body and "raw" not in body["sources"][0]
    assert "x-webrouter-cost-usd" not in response.headers
    assert [(call.provider, call.method, call.subject) for call in vendor.ledger.calls] == [
        ("vendor-a", "live_data_sources", "5:2")
    ]
    assert recorded(rig) == ([], [])


async def test_one_source_is_described(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    response = await client.get(ONE, params={"provider": "vendor-b"})
    assert response.status_code == 200 and response.json()["name"] == SOURCE and "raw" not in response.json()
    assert [(call.provider, call.subject) for call in vendor.ledger.calls] == [("vendor-b", SOURCE)]


@pytest.mark.parametrize("path", [PAGE, ONE])
async def test_include_raw_keeps_the_backends_payloads(client: httpx.AsyncClient, path: str) -> None:
    body = (await client.get(path, params={"provider": "vendor-a", "include_raw": "true"})).json()
    assert body["raw"] and (path == ONE or body["sources"][0]["raw"])


@pytest.mark.parametrize("path", [PAGE, ONE])
async def test_a_backend_outside_the_grant_is_never_asked(rig: Rig, vendor: FakeVendor, path: str) -> None:
    app = rig.app(grants=lambda _: Grant(SET, providers=frozenset({"vendor-a"})))
    async with rig.client(app) as client:
        refusal(await client.get(path, params={"provider": "vendor-b"}), 403, "vendor_not_allowed")
    assert not vendor.ledger.calls


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"provider": "auto"},
        {"provider": "vendor-a", "limit": "0"},
        {"provider": "vendor-a", "limit": "101"},
        {"provider": "vendor-a", "page": "2"},
    ],
)
async def test_a_bad_query_is_refused_before_any_backend(
    client: httpx.AsyncClient, vendor: FakeVendor, params: dict[str, str]
) -> None:
    refusal(await client.get(PAGE, params=params), 400, "invalid_request")
    assert not vendor.ledger.calls


async def test_a_parameter_given_twice_is_refused(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    refusal(await client.get(f"{PAGE}?provider=vendor-a&provider=vendor-b"), 400, "invalid_request")
    assert not vendor.ledger.calls


async def test_a_backends_failure_is_a_502_without_its_message(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "live_data_sources", Step.fail(503))
    error = refusal(await client.get(PAGE, params={"provider": "vendor-a"}), 502, "provider_error")
    assert "503" not in error["message"] and "fake" not in error["message"]


async def test_a_read_counts_against_the_keys_rate_limit(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(config(limits={"key": {"rpm": 1}}))) as client:
        assert (await client.get(ONE, params={"provider": "vendor-a"})).status_code == 200
        refusal(await client.get(ONE, params={"provider": "vendor-a"}), 429, "rate_limited")
    assert len(vendor.ledger.calls) == 1


async def test_keywords_narrow_the_page(client: httpx.AsyncClient) -> None:
    response = await client.get(PAGE, params={"provider": "vendor-a", "query": "no such site"})
    assert response.status_code == 200 and response.json()["sources"] == []
