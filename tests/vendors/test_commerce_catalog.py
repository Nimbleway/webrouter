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


@pytest.mark.parametrize(
    ("endpoint", "target", "body"),
    [
        ("orbitsearch.profile.enrich", {"profile_id": "example-person"}, {}),
        ("orbitsearch.profile.enrich_batch", {"profile_ids": ["example-person"]}, {"profile_ids": ["example-person"]}),
    ],
)
@pytest.mark.parametrize("operation", ["partial", "full", "regenerate"])
def test_orbit_profile_enrichment_only_accepts_quick(
    endpoint: str,
    target: dict[str, object],
    body: dict[str, object],
    operation: str,
    catalog: VendorCatalog,
    recorder: Recorder,
    make_caller: MakeCaller,
) -> None:
    caller = make_caller(recorder, {"orbitsearch": {"api_key": "test-key"}})
    with pytest.raises(UnsupportedParameterError, match="operation"):
        _call(caller, catalog, endpoint, {**target, "operation": operation})
    assert not recorder.requests

    _call(caller, catalog, endpoint, {**target, "operation": "quick"})
    assert recorder.body() == {**body, "operation": "quick"}


def test_orbit_batch_poll_uses_the_raw_child_request_id(
    catalog: VendorCatalog, recorder: Recorder, make_caller: MakeCaller
) -> None:
    status_endpoint = "orbitsearch.enrich.status"
    batch = catalog.endpoint("orbitsearch.profile.enrich_batch")
    guidance = " ".join(note for note in batch.notes if status_endpoint in note)
    assert "child request_id" in guidance
    assert "passed as it is" in guidance

    caller = make_caller(recorder, {"orbitsearch": {"api_key": "test-key"}})
    _call(caller, catalog, status_endpoint, {"request_id": "batch-id:example-person"})
    assert recorder.last.url.raw_path == b"/v3/enrich/requests/batch-id%3Aexample-person"


@pytest.mark.parametrize("endpoint", ["channel3.products.image_search", "channel3.products.in_image"])
def test_channel3_image_search_sends_shopper_id_in_header(
    endpoint: str, catalog: VendorCatalog, recorder: Recorder, make_caller: MakeCaller
) -> None:
    caller = make_caller(recorder, {"channel3": {"api_key": "test-key"}})
    image = {"image_url": "https://example.com/images/chair.jpg"}
    _call(caller, catalog, endpoint, {**image, "user_id": "example-shopper"})

    assert recorder.last.headers["x-user-id"] == "example-shopper"
    assert recorder.body() == image


def test_accuweather_summary_omits_products_outside_the_catalog(catalog: VendorCatalog) -> None:
    unsupported = ("past-24-hour conditions", "forecast alarms", "tropical storms", "radar imagery")
    summary = catalog.vendor("accuweather").summary.lower()
    assert not [product for product in unsupported if product in summary]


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


@pytest.mark.parametrize(
    ("endpoint", "route"),
    [
        ("jinko.flights.dates", {"origins": ["LAX"], "destinations": ["NYC"], "trip_type": "oneway"}),
        ("jinko.flights.lowest_fare", {"origins": ["LAX"], "destinations": ["NYC"], "trip_type": "oneway"}),
        ("jinko.flights.price_snapshot", {"origin": "LAX", "destination": "NYC", "departure_date": "2027-06-10"}),
        (
            "jinko.flights.schedule",
            {"origin": "LAX", "destination": "NYC", "departure_date": "2027-06-10", "trip_type": "oneway"},
        ),
    ],
)
def test_jinko_flight_reads_send_city_and_airport_types(
    endpoint: str, route: dict[str, object], catalog: VendorCatalog, recorder: Recorder, make_caller: MakeCaller
) -> None:
    params = {**route, "origin_type": "airport", "destination_type": "city"}
    _call(make_caller(recorder, {"jinko": {"api_key": "test-key"}}), catalog, endpoint, params)

    assert recorder.body() == params


def test_jinko_setup_names_the_host_that_requires_each_key(catalog: VendorCatalog) -> None:
    page = vendor_page(catalog.vendor("jinko"), {})
    assert "| `JINKO_API_KEY` | required when `JINKO_API_HOST=api.gojinko.com` |" in page
    assert "| `JINKO_SANDBOX_API_KEY` | required when `JINKO_API_HOST=api.sandbox.gojinko.com` |" in page
