"""UNHCR query lists use the API's bracketed parameter names."""

from __future__ import annotations

from contextlib import closing
from typing import Any

import httpx
import pytest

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


@pytest.mark.parametrize(
    ("endpoint", "name", "values"),
    [
        ("unhcr.population.get", "year", [2020, 2021]),
        ("unhcr.demographics.get", "columns", ["refugees", "asylum_seekers"]),
        ("unhcr.countries.list", "region", ["Middle Africa", "Southern Africa"]),
        ("unhcr.countries.list", "unhcr_region", [2, 3]),
    ],
)
def test_multiple_values_use_bracketed_names(endpoint: str, name: str, values: list[str] | list[int]) -> None:
    request = _send({}, endpoint, {name: values})
    assert request.url.params.get_list(f"{name}[]") == [str(value) for value in values]
    assert name not in request.url.params
