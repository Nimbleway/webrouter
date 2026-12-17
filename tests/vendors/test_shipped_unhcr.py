"""UNHCR: several years go out as year[] so the API returns every one."""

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


def test_two_years_are_sent_as_year_brackets() -> None:
    request = _send({}, "unhcr.population.get", {"year": [2020, 2021]})
    assert request.url.params.get_list("year[]") == ["2020", "2021"]
    assert "year" not in request.url.params
