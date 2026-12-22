"""Yotpo and Affiliate.com requests as the shipped catalog sends them."""

from __future__ import annotations

from contextlib import closing
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import ValidationError

from tests.vendors.conftest import Recorder
from web_router import MissingParameterError, UnsupportedParameterError, WebRouter
from web_router.vendors.caller import VendorCaller
from web_router.vendors.catalog import get_catalog
from web_router.vendors.plan import plan_endpoint
from web_router.vendors.schema import VendorEndpoint


def _send(credentials: dict[str, dict[str, str]], endpoint: str, params: dict[str, Any]) -> httpx.Request:
    catalog = get_catalog()
    recorder = Recorder(lambda request: httpx.Response(200, json={"access_token": "minted", "expires_in": 3600}))
    caller = VendorCaller(credentials, catalog=catalog, transport=httpx.MockTransport(recorder))
    found = catalog.endpoint(endpoint)
    with closing(caller):
        caller.send(plan_endpoint(catalog.vendor(found.vendor), found, params))
    return recorder.last


_YOTPO = {"yotpo": {"api_token": "store-token", "loyalty_guid": "guid", "loyalty_api_key": "loyalty-key"}}

_YOTPO_HEADERS = {"x-yotpo-token", "x-guid", "x-api-key"}


def test_a_yotpo_storefront_read_carries_no_merchant_credential() -> None:
    request = _send(_YOTPO, "yotpo.storefront.store_reviews", {"storeId": "abc"})
    sent = {k.lower() for k in request.headers}
    assert not sent & _YOTPO_HEADERS


def test_a_yotpo_reward_instances_page_can_be_cursor_only() -> None:
    request = _send(_YOTPO, "yotpo.loyalty.reward_instances", {"store_id": "abc", "page_info": "cursor"})
    assert dict(request.url.params) == {"page_info": "cursor"}


def test_affiliate_merchant_types_go_out_as_type_brackets() -> None:
    request = _send({"affiliate": {"api_key": "k"}}, "affiliate.merchants.list", {"type": ["products", "service"]})
    assert request.url.params.get_list("type[]") == ["products", "service"]


@pytest.mark.parametrize(
    ("host", "path", "expected"),
    [
        ("storefront", "/loyalty/store-settings", {}),
        ("cdn", "/v1/widget/abc/products/123/reviews.json", {}),
        ("loyalty", "/api/public/v1/redemption_options", {}),
        (None, "/apps/abc/top_reviews", {}),
        (None, "/core/v3/stores/abc/orders", {"x-yotpo-token": "store-token"}),
        ("loyalty", "/v3/stores/abc/reward_instances", {"x-yotpo-token": "store-token"}),
        ("loyalty", "/api/v2/vip_tiers", {"x-guid": "guid", "x-api-key": "loyalty-key"}),
    ],
)
def test_yotpo_raw_requests_scope_merchant_credentials(host: str | None, path: str, expected: dict[str, str]) -> None:
    recorder = Recorder()
    with WebRouter(data_api_credentials=_YOTPO) as router:
        router._vendor_caller = VendorCaller(router.vendor_credential_source(), transport=httpx.MockTransport(recorder))
        router.data_api_request("yotpo", "GET", path, host=host)

    assert {k: v for k, v in recorder.last.headers.items() if k in _YOTPO_HEADERS} == expected


def test_kroger_location_and_product_calls_use_separate_tokens() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={})
        form = parse_qs(request.content.decode())
        token = "products" if "scope" in form else "locations"
        return httpx.Response(200, json={"access_token": token, "expires_in": 3600})

    credentials = {"kroger": {"client_id": "test-client", "client_secret": "test-secret"}}
    recorder = Recorder(respond)
    with WebRouter(data_api_credentials=credentials) as router:
        router._vendor_caller = VendorCaller(router.vendor_credential_source(), transport=httpx.MockTransport(recorder))
        router.call_data_api("kroger.locations.search", {"zip_code": "45044"})
        router.call_data_api("kroger.products.search", {"term": "milk"})
        router.call_data_api("kroger.departments.list")

    location_token, location, product_token, product, departments = recorder.requests
    assert parse_qs(location_token.content.decode()) == {"grant_type": ["client_credentials"]}
    assert parse_qs(product_token.content.decode()) == {
        "grant_type": ["client_credentials"],
        "scope": ["product.compact"],
    }
    assert location.headers["Authorization"] == departments.headers["Authorization"] == "Bearer locations"
    assert product.headers["Authorization"] == "Bearer products"


@pytest.mark.parametrize(
    ("endpoint", "ids"),
    [
        ("tripadvisor.locations.get_many", "188151,190420"),
        ("tripadvisor.geos.get_many", "187147,188151"),
    ],
)
def test_tripadvisor_batch_ids_use_one_comma_separated_parameter(endpoint: str, ids: str) -> None:
    catalog = get_catalog()
    found = catalog.endpoint(endpoint)
    assert found.params["id"].type == "string"
    request = _send({"tripadvisor": {"api_key": "test-key"}}, endpoint, {"id": ids, "locale": ["en-US", "fr-FR"]})
    assert request.url.params.get_list("id") == [ids]
    assert request.url.params.get_list("locale") == ["en-US", "fr-FR"]


def test_kroger_lists_products_without_filters() -> None:
    request = _send(
        {"kroger": {"client_id": "fake-client", "client_secret": "fake-secret"}}, "kroger.products.search", {}
    )
    assert request.url.path == "/v1/products"
    assert not request.url.params


def test_endpoint_oauth_scope_rejects_placeholders() -> None:
    endpoint = get_catalog().endpoint("kroger.locations.search")
    with pytest.raises(ValidationError, match="oauth_scope"):
        VendorEndpoint.model_validate({**endpoint.model_dump(), "oauth_scope": "{placeholder}"})


@pytest.mark.parametrize("endpoint", ["tripadvisor.locations.nearby", "tripadvisor.catalog.nearby"])
@pytest.mark.parametrize(
    "params",
    [
        {"lat": 0, "lon": 0, "radius": 1, "unit": "KM"},
        {"location_id": "188151", "radius": 1},
        {"sw_lat": 0, "sw_lon": 0, "ne_lat": 1, "ne_lon": 1},
    ],
)
def test_tripadvisor_nearby_sends_one_complete_area(endpoint: str, params: dict[str, Any]) -> None:
    request = _send({"tripadvisor": {"api_key": "fake-key"}}, endpoint, {**params, "category": "HOTEL"})
    assert dict(request.url.params) == {**{key: str(value) for key, value in params.items()}, "category": "HOTEL"}


@pytest.mark.parametrize("empty_selector", [None, "", [], (), {}])
def test_tripadvisor_nearby_omits_empty_selectors(empty_selector: Any) -> None:
    request = _send(
        {"tripadvisor": {"api_key": "fake-key"}},
        "tripadvisor.locations.nearby",
        {"lat": 0, "lon": 0, "radius": 1, "location_id": empty_selector},
    )
    assert dict(request.url.params) == {"lat": "0", "lon": "0", "radius": "1"}


@pytest.mark.parametrize("endpoint", ["tripadvisor.locations.nearby", "tripadvisor.catalog.nearby"])
@pytest.mark.parametrize(
    ("params", "error"),
    [
        ({}, MissingParameterError),
        ({"lat": 0, "radius": 1}, MissingParameterError),
        ({"sw_lat": 0, "sw_lon": 0, "ne_lat": 1}, MissingParameterError),
        ({"location_id": "188151", "lat": 0, "lon": 0, "radius": 1}, UnsupportedParameterError),
        ({"sw_lat": 0, "sw_lon": 0, "ne_lat": 1, "ne_lon": 1, "radius": 1}, UnsupportedParameterError),
    ],
)
def test_tripadvisor_nearby_refuses_invalid_areas(
    endpoint: str, params: dict[str, Any], error: type[Exception]
) -> None:
    recorder = Recorder()
    with WebRouter(data_api_credentials={"tripadvisor": {"api_key": "fake-key"}}) as router:
        router._vendor_caller = VendorCaller(router.vendor_credential_source(), transport=httpx.MockTransport(recorder))
        with pytest.raises(error, match="one complete group"):
            router.call_data_api(endpoint, params)
    assert not recorder.requests
