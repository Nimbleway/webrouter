"""Apple Ads: org-scoped calls need the orgId; the discovery calls run without it."""

from __future__ import annotations

from contextlib import closing
from typing import Any

import httpx
import pytest

from tests.vendors.conftest import Recorder
from web_router.exceptions import ConfigurationError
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


_KEYS = {"client_id": "SEARCHADS.id", "client_secret": "signed-jwt"}


def test_an_org_scoped_call_without_the_org_id_is_refused_before_sending() -> None:
    with pytest.raises(ConfigurationError, match="APPLE_ADS_ORG_ID"):
        _send({"apple-ads": _KEYS}, "apple-ads.campaigns.list", {})


def test_an_org_scoped_call_carries_the_org_context() -> None:
    request = _send({"apple-ads": {**_KEYS, "org_id": "40669820"}}, "apple-ads.campaigns.list", {})
    assert request.headers["x-ap-context"] == "orgId=40669820"


def test_acls_list_runs_without_the_org_id() -> None:
    request = _send({"apple-ads": _KEYS}, "apple-ads.acls.list", {})
    assert "x-ap-context" not in request.headers
