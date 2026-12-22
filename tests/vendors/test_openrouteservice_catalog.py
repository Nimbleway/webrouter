"""Verify the matrix and POI request shapes in the shipped catalog."""

from __future__ import annotations

from contextlib import closing

import httpx
import pytest

from tests.vendors.conftest import Recorder
from web_router.vendors.caller import VendorCaller
from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.plan import endpoint_plan


def test_matrix_sends_string_indices_and_all() -> None:
    endpoint = builtin_catalog().endpoint("openrouteservice.matrix.get")
    assert endpoint.params["sources"].type == endpoint.params["destinations"].type == "array"
    body = {
        "locations": endpoint.params["locations"].example,
        "sources": endpoint.params["sources"].example,
        "destinations": endpoint.params["destinations"].example,
    }

    recorder = Recorder()
    with closing(
        VendorCaller({"openrouteservice": {"api_key": "example-key"}}, transport=httpx.MockTransport(recorder))
    ) as caller:
        caller.send(endpoint_plan(endpoint.id, {"profile": "driving-car", **body}))
        assert recorder.last.url.path == "/openrouteservice/v2/matrix/driving-car"
        assert recorder.body() == {**body, "sources": ["0", "1"], "destinations": ["2", "3"]}

        all_locations = {"locations": body["locations"], "sources": ["all"]}
        caller.send(endpoint_plan(endpoint.id, {"profile": "driving-car", **all_locations}))
        assert recorder.body() == all_locations


@pytest.mark.parametrize(
    "body",
    [
        {"request": "list"},
        {"request": "pois", "geometry": {"bbox": [[8.78, 53.04], [8.80, 53.07]]}},
        {"request": "stats", "geometry": {"geojson": {"type": "Point", "coordinates": [8.8, 53.07]}, "buffer": 100}},
    ],
)
def test_pois_send_category_lists_without_geometry_and_spatial_requests_with_it(body: dict[str, object]) -> None:
    recorder = Recorder()
    with closing(
        VendorCaller({"openrouteservice": {"api_key": "example-key"}}, transport=httpx.MockTransport(recorder))
    ) as caller:
        caller.send(endpoint_plan("openrouteservice.pois.search", body))

    assert recorder.last.method == "POST"
    assert recorder.last.url.path == "/openpoiservice/v0/pois"
    assert recorder.body() == body
