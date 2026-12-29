"""The live data catalogue over REST: the grant is checked before any backend is asked, nothing is billed."""

from __future__ import annotations

from urllib.parse import quote

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.live_data import BROKEN, MISSING, PARTIAL_OFFSET, SOURCE, VENDOR_WORDS
from tests.gateway.api.conftest import SET, Rig, config
from tests.gateway.api.test_live_data import recorded
from tests.gateway.api.test_refusals import refusal
from web_router_gateway.api.constants import MSG_PART_UNANSWERED, MSG_UNKNOWN_SOURCE
from web_router_gateway.execution import Grant

PAGE = "/v1/live_data/sources"
ONE = f"{PAGE}/{SOURCE}"


async def test_a_page_lists_the_named_backends_sources_without_raw(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        response = await client.get(PAGE, params={"vendor": "vendor-a", "limit": "5", "offset": "2"})
    body = response.json()
    assert response.status_code == 200, body
    assert [source["name"] for source in body["sources"]] == [SOURCE] and body["vendor"] == "vendor-a"
    assert "raw" not in body and "raw" not in body["sources"][0]
    assert (
        "provider" not in body and body["sources"][0]["vendor"] == "vendor-a" and "provider" not in body["sources"][0]
    )
    assert "x-webrouter-cost-usd" not in response.headers and response.headers["cache-control"] == "no-store"
    assert len(response.headers["x-webrouter-request-id"]) == 32
    assert [(call.provider, call.method, call.subject) for call in vendor.ledger.calls] == [
        ("vendor-a", "live_data_sources", "5:2")
    ]
    assert recorded(rig) == ([], [])


async def test_one_source_is_described(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    response = await client.get(ONE, params={"vendor": "vendor-b"})
    assert response.status_code == 200 and response.json()["name"] == SOURCE and "raw" not in response.json()
    assert [(call.provider, call.subject) for call in vendor.ledger.calls] == [("vendor-b", SOURCE)]


@pytest.mark.parametrize("path", [PAGE, ONE])
async def test_include_raw_keeps_the_backends_payloads(client: httpx.AsyncClient, path: str) -> None:
    body = (await client.get(path, params={"vendor": "vendor-a", "include_raw": "true"})).json()
    assert body["raw"] and (path == ONE or body["sources"][0]["raw"])


@pytest.mark.parametrize("path", [PAGE, ONE])
async def test_a_backend_outside_the_grant_is_never_asked(rig: Rig, vendor: FakeVendor, path: str) -> None:
    app = rig.app(grants=lambda _: Grant(SET, providers=frozenset({"vendor-a"})))
    async with rig.client(app) as client:
        refusal(await client.get(path, params={"vendor": "vendor-b"}), 403, "vendor_not_allowed")
    assert not vendor.ledger.calls


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"vendor": "auto"},
        {"vendor": "live_data:vendor-a"},
        {"vendor": "vendor-a", "limit": "0"},
        {"vendor": "vendor-a", "limit": "101"},
        {"vendor": "vendor-a", "page": "2"},
    ],
)
async def test_a_bad_query_is_refused_before_any_backend(
    client: httpx.AsyncClient, vendor: FakeVendor, params: dict[str, str]
) -> None:
    refusal(await client.get(PAGE, params=params), 400, "invalid_request")
    assert not vendor.ledger.calls


async def test_a_parameter_given_twice_is_refused(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    refusal(await client.get(f"{PAGE}?vendor=vendor-a&vendor=vendor-b"), 400, "invalid_request")
    assert not vendor.ledger.calls


async def test_a_read_counts_against_the_keys_rate_limit(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(config(limits={"key": {"rpm": 1}}))) as client:
        assert (await client.get(ONE, params={"vendor": "vendor-a"})).status_code == 200
        refusal(await client.get(ONE, params={"vendor": "vendor-a"}), 429, "rate_limited")
    assert len(vendor.ledger.calls) == 1


async def test_keywords_narrow_the_page(client: httpx.AsyncClient) -> None:
    response = await client.get(PAGE, params={"vendor": "vendor-a", "query": "no such site"})
    assert response.status_code == 200 and response.json()["sources"] == []


@pytest.mark.parametrize("path", [PAGE, ONE])
async def test_a_read_without_a_key_is_refused(rig: Rig, vendor: FakeVendor, path: str) -> None:
    async with rig.client(rig.app()) as client:
        client.headers.pop("Authorization")
        refusal(await client.get(path, params={"vendor": "vendor-a"}), 401, "invalid_key")
    assert not vendor.ledger.calls


@pytest.mark.parametrize("name", ["owner/actor-name", "a b%c?d#e", "ünï/çødé/ü"])
async def test_every_kind_of_source_name_reaches_the_backend(
    client: httpx.AsyncClient, vendor: FakeVendor, name: str
) -> None:
    response = await client.get(f"{PAGE}/{quote(name, safe='/')}", params={"vendor": "vendor-a"})
    assert response.status_code == 200
    assert [call.subject for call in vendor.ledger.calls] == [name]


async def test_an_empty_name_is_refused(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    refusal(await client.get(f"{PAGE}/", params={"vendor": "vendor-a"}), 400, "invalid_request")
    assert not vendor.ledger.calls


async def test_a_backends_own_words_never_reach_the_caller(client: httpx.AsyncClient) -> None:
    broken = await client.get(f"{PAGE}/{BROKEN}", params={"vendor": "vendor-a", "include_raw": "true"})
    refusal(broken, 502, "vendor_error")
    partial = await client.get(PAGE, params={"vendor": "vendor-a", "offset": PARTIAL_OFFSET, "include_raw": "true"})
    assert partial.status_code == 200 and partial.json()["failures"] == {"part-b": MSG_PART_UNANSWERED}
    assert "raw" not in partial.json() and "raw" not in partial.json()["sources"][0]
    assert VENDOR_WORDS not in broken.text + partial.text


async def test_a_source_the_backend_lacks_is_the_callers_400(client: httpx.AsyncClient) -> None:
    response = await client.get(f"{PAGE}/{MISSING}", params={"vendor": "vendor-a"})
    assert refusal(response, 400, "invalid_request")["message"] == MSG_UNKNOWN_SOURCE
    assert VENDOR_WORDS not in response.text and response.headers["cache-control"] == "no-store"


async def test_a_backend_not_configured_is_a_422(client: httpx.AsyncClient) -> None:
    refusal(await client.get(ONE, params={"vendor": "nobody"}), 422, "no_backend_configured")


async def test_a_catalogue_read_names_its_backend_so_a_refused_profile_does_not_stop_it(rig: Rig) -> None:
    async with rig.client(rig.app(grants=lambda _: Grant(SET, profile="ranked", routing_refused=True))) as client:
        assert (await client.get(ONE, params={"vendor": "vendor-b"})).status_code == 200
