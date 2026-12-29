"""Apple Ads: org-scoped calls need the orgId; the discovery calls run without it."""

from __future__ import annotations

from contextlib import closing

import httpx
import pytest

from tests.vendors.conftest import Recorder
from web_router.exceptions import ConfigurationError
from web_router.vendors.caller import VendorCaller
from web_router.vendors.catalog import get_catalog
from web_router.vendors.plan import plan_endpoint
from web_router.vendors.types import VendorResponse


def _send(credentials: dict[str, str], endpoint: str) -> tuple[httpx.Request, VendorResponse]:
    catalog = get_catalog()

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "appleid.apple.com":
            return httpx.Response(200, json={"access_token": "minted-access-token", "expires_in": 3600})
        return httpx.Response(200, json={"data": [{"name": "Campaign 40669820 launch", "orgId": 40669820}]})

    recorder = Recorder(respond)
    caller = VendorCaller({"apple-ads": credentials}, catalog=catalog, transport=httpx.MockTransport(recorder))
    found = catalog.endpoint(endpoint)
    with closing(caller):
        response = caller.send(plan_endpoint(catalog.vendor(found.vendor), found, {}))
    return recorder.last, response


_KEYS = {"client_id": "SEARCHADS.id", "client_secret": "signed-jwt"}


def test_an_org_scoped_call_without_the_org_id_is_refused_before_sending() -> None:
    with pytest.raises(ConfigurationError, match="APPLE_ADS_ORG_ID"):
        _send(_KEYS, "apple-ads.campaigns.list")


def test_an_org_scoped_call_sends_context_and_preserves_campaign_data() -> None:
    request, response = _send({**_KEYS, "org_id": "40669820"}, "apple-ads.campaigns.list")
    assert request.headers["x-ap-context"] == "orgId=40669820"
    assert request.headers["authorization"] == "Bearer minted-access-token"
    assert response.data == {"data": [{"name": "Campaign 40669820 launch", "orgId": 40669820}]}


@pytest.mark.parametrize("endpoint", ["apple-ads.acls.list", "apple-ads.me.get"])
def test_discovery_runs_without_the_org_id(endpoint: str) -> None:
    request, _ = _send(_KEYS, endpoint)
    assert "x-ap-context" not in request.headers
