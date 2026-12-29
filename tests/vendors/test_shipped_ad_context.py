"""Account context on the shipped Microsoft and Amazon Ads endpoints."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from tests.vendors.conftest import Recorder
from web_router import WebRouter
from web_router.exceptions import MissingParameterError
from web_router.vendors.caller import VendorCaller

_OAUTH = {"client_id": "test-client", "client_secret": "test-client-secret", "refresh_token": "test-refresh-token"}


@pytest.fixture
def ad_router() -> Iterator[tuple[WebRouter, Recorder]]:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "test-access-token", "expires_in": 3600})
        return httpx.Response(200, json={"ok": True})

    recorder = Recorder(respond)
    credentials = {
        "amazon-ads": _OAUTH,
        "microsoft-ads": {**_OAUTH, "developer_token": "test-developer-token", "customer_id": "123"},
    }
    with WebRouter(data_api_credentials=credentials) as router:
        router._vendor_caller = VendorCaller(router.vendor_credential_source(), transport=httpx.MockTransport(recorder))
        yield router, recorder


@pytest.mark.parametrize(
    ("operation", "extra_params"),
    [("get_campaigns_by_account_id", {}), ("get_campaigns_by_ids", {"CampaignIds": ["789"]})],
)
def test_microsoft_campaign_lookup_requires_account_context(
    ad_router: tuple[WebRouter, Recorder], operation: str, extra_params: dict[str, Any]
) -> None:
    router, recorder = ad_router
    endpoint = f"microsoft-ads.campaign.{operation}"
    params = {"AccountId": "456", **extra_params}

    with pytest.raises(MissingParameterError, match="CustomerAccountId"):
        router.call_data_api(endpoint, params)

    assert recorder.requests == []
    router.call_data_api(endpoint, {**params, "CustomerAccountId": "456"})
    assert recorder.last.headers["CustomerAccountId"] == recorder.body()["AccountId"] == "456"
    assert recorder.last.headers["CustomerId"] == "123"


@pytest.mark.parametrize(
    ("argument", "header", "other_header", "ad_product"),
    [
        ("profile_id", "Amazon-Advertising-API-Scope", "Amazon-Ads-AccountId", "SPONSORED_PRODUCTS"),
        ("ads_account_id", "Amazon-Ads-AccountId", "Amazon-Advertising-API-Scope", "DEMAND_SIDE_PLATFORM"),
    ],
)
def test_amazon_report_create_and_get_send_the_same_scope(
    ad_router: tuple[WebRouter, Recorder], argument: str, header: str, other_header: str, ad_product: str
) -> None:
    router, recorder = ad_router
    scope = {argument: "123456"}
    params = {
        **scope,
        "configuration": {"adProduct": ad_product},
        "startDate": "2026-11-01",
        "endDate": "2026-11-07",
        "content_type": "application/vnd.createasyncreportrequest.v3+json",
        "accept": "application/vnd.createasyncreportresponse.v3+json",
    }

    router.call_data_api("amazon-ads.reports.create", params)
    router.call_data_api(
        "amazon-ads.reports.get",
        {**scope, "reportId": "report-123", "accept": "application/vnd.getasyncreportresponse.v3+json"},
    )

    create, get = recorder.requests[-2:]
    assert (create.method, create.url.path) == ("POST", "/reporting/reports")
    assert (get.method, get.url.path) == ("GET", "/reporting/reports/report-123")
    for request in (create, get):
        assert request.headers[header] == "123456"
        assert other_header not in request.headers
