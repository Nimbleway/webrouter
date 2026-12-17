"""Yotpo and Affiliate.com requests as the shipped catalog sends them."""

from __future__ import annotations

from contextlib import closing
from typing import Any

import httpx

from tests.vendors.conftest import Recorder
from web_router.vendors.caller import VendorCaller
from web_router.vendors.catalog import get_catalog
from web_router.vendors.plan import plan_endpoint


def _send(credentials: dict[str, dict[str, str]], endpoint: str, params: dict[str, Any]) -> httpx.Request:
    catalog = get_catalog()
    recorder = Recorder(lambda request: httpx.Response(200, json={"access_token": "minted", "expires_in": 3600}))
    caller = VendorCaller(credentials, catalog=catalog, transport=httpx.MockTransport(recorder))
    found = catalog.endpoint(endpoint)
    with closing(caller):
        caller.send(plan_endpoint(catalog.vendor(found.vendor), found, params))
    return recorder.last


_YOTPO = {"yotpo": {"api_token": "store-token", "loyalty_guid": "guid", "loyalty_api_key": "loyalty-key"}}


def test_a_yotpo_storefront_read_carries_no_merchant_credential() -> None:
    request = _send(_YOTPO, "yotpo.storefront.store_reviews", {"storeId": "abc"})
    sent = {k.lower() for k in request.headers}
    assert not sent & {"x-yotpo-token", "x-guid", "x-api-key"}


def test_a_yotpo_reward_instances_page_can_be_cursor_only() -> None:
    request = _send(_YOTPO, "yotpo.loyalty.reward_instances", {"store_id": "abc", "page_info": "cursor"})
    assert dict(request.url.params) == {"page_info": "cursor"}


def test_affiliate_merchant_types_go_out_as_type_brackets() -> None:
    request = _send({"affiliate": {"api_key": "k"}}, "affiliate.merchants.list", {"type": ["products", "service"]})
    assert request.url.params.get_list("type[]") == ["products", "service"]
