"""Regression checks for catalog inputs and credentials using recorded requests."""

from __future__ import annotations

import pytest

from scripts.data_api_page import vendor_page
from tests.vendors.conftest import MakeCaller, Recorder, _call
from web_router.exceptions import UnsupportedParameterError
from web_router.vendors.catalog import VendorCatalog, builtin_catalog


@pytest.fixture
def catalog() -> VendorCatalog:
    return builtin_catalog()


@pytest.mark.parametrize("operation", ["partial", "full", "regenerate"])
def test_orbit_profile_enrichment_only_accepts_quick(
    operation: str, catalog: VendorCatalog, recorder: Recorder, make_caller: MakeCaller
) -> None:
    caller = make_caller(recorder, {"orbitsearch": {"api_key": "test-key"}})
    endpoint = "orbitsearch.profile.enrich"
    params = {"profile_id": "example-person", "operation": operation}
    with pytest.raises(UnsupportedParameterError, match="operation"):
        _call(caller, catalog, endpoint, params)
    assert not recorder.requests

    _call(caller, catalog, endpoint, {**params, "operation": "quick"})
    assert recorder.body() == {"operation": "quick"}


@pytest.mark.parametrize("credentials", [{}, {"gloria": {"api_key": "test-key"}}])
def test_gloria_feed_categories_never_sends_a_key(
    credentials: dict[str, dict[str, str]], catalog: VendorCatalog, recorder: Recorder, make_caller: MakeCaller
) -> None:
    _call(make_caller(recorder, credentials), catalog, "gloria.feed_categories.list", {})
    assert recorder.last.url.path == "/available-feed-categories"
    assert "Authorization" not in recorder.last.headers
    assert not recorder.last.url.query


@pytest.mark.parametrize("endpoint", ["jinko.flights.calendar", "jinko.flights.destinations"])
@pytest.mark.parametrize(
    "return_filter",
    [
        {"return_dates": ["2027-06-17"]},
        {"return_date_ranges": [{"start": "2027-06-16", "end": "2027-06-18"}]},
    ],
)
def test_jinko_cached_flights_send_airport_and_return_filters(
    endpoint: str, return_filter: dict[str, object], catalog: VendorCatalog, recorder: Recorder, make_caller: MakeCaller
) -> None:
    params = {
        "origins": ["LAX"],
        "origin_type": "airport",
        "destinations": ["NYC"],
        "destination_type": "city",
        "trip_type": "roundtrip",
        "departure_dates": ["2027-06-10"],
        **return_filter,
    }
    for name in ("origin_type", "destination_type"):
        assert set(catalog.endpoint(endpoint).params[name].enum or []) == {"airport", "city"}

    _call(make_caller(recorder, {"jinko": {"api_key": "test-key"}}), catalog, endpoint, params)
    assert recorder.body() == params


def test_jinko_setup_names_the_host_that_requires_each_key(catalog: VendorCatalog) -> None:
    page = vendor_page(catalog.vendor("jinko"), {})
    assert "| `JINKO_API_KEY` | required when `JINKO_API_HOST=api.gojinko.com` |" in page
    assert "| `JINKO_SANDBOX_API_KEY` | required when `JINKO_API_HOST=api.sandbox.gojinko.com` |" in page
