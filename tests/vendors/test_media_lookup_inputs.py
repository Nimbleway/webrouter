"""Media lookup selectors are checked before requests are sent."""

from __future__ import annotations

import ast

import pytest
from pydantic import ValidationError

from scripts.data_api_page import python_call
from web_router.exceptions import MissingParameterError, UnsupportedParameterError
from web_router.mcp.shaping_vendors import shape_endpoint
from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.credentials import EnvCredentials
from web_router.vendors.plan import plan_endpoint
from web_router.vendors.schema import VendorEndpoint

_PLACE_IDS = {"place_id": "4KO02SibApitvSBieQ", "woe_id": 2459115}
_TV_IDS = {"thetvdb": 81189, "imdb": "tt0944947", "tvrage": 24493}
_PARTICLE_IDS = {"sponsor_id": "sample-sponsor", "company_id": "example.com"}


@pytest.mark.parametrize(
    ("endpoint_id", "selectors"),
    [
        ("flickr.groups.get_info", {"group_id": "34427469792@N01", "group_path_alias": "example"}),
        ("flickr.places.get_children_with_photos_public", _PLACE_IDS),
        ("flickr.places.get_info", _PLACE_IDS),
        ("flickr.places.get_shape_history", _PLACE_IDS),
        ("flickr.places.tags_for_place", _PLACE_IDS),
        ("tvmaze.lookup.show", _TV_IDS),
    ],
)
def test_lookup_requires_and_preserves_alternatives(endpoint_id: str, selectors: dict[str, str | int]) -> None:
    catalog = builtin_catalog()
    endpoint = catalog.endpoint(endpoint_id)
    vendor = catalog.vendor(endpoint.vendor)
    fixed = {"method": endpoint.params["method"].example} if "method" in endpoint.params else {}

    with pytest.raises(MissingParameterError, match="requires at least one") as exc:
        plan_endpoint(vendor, endpoint, fixed)
    assert exc.value.parameters == sorted(selectors)

    for supplied in [*({key: value} for key, value in selectors.items()), selectors]:
        plan = plan_endpoint(vendor, endpoint, {**fixed, **supplied})
        assert dict(plan.query) == {key: str(value) for key, value in {**fixed, **supplied}.items()}


def test_particle_timeseries_requires_exactly_one_selector() -> None:
    catalog = builtin_catalog()
    endpoint = catalog.endpoint("particle.podcasts.advertising.timeseries")
    vendor = catalog.vendor(endpoint.vendor)
    with pytest.raises(MissingParameterError, match="requires exactly one"):
        plan_endpoint(vendor, endpoint, {"sponsor_id": "", "interval": "week"})

    with pytest.raises(UnsupportedParameterError, match="accepts only one") as exc:
        plan_endpoint(vendor, endpoint, _PARTICLE_IDS)
    assert exc.value.parameters == sorted(_PARTICLE_IDS)
    with pytest.raises(UnsupportedParameterError, match="accepts only one"):
        plan_endpoint(vendor, endpoint, {"company_id": "example.com", "sponsor_id": ""})

    for name, value in _PARTICLE_IDS.items():
        params = {name: value, "interval": "week"}
        assert dict(plan_endpoint(vendor, endpoint, params).query) == params

    detail = shape_endpoint(endpoint, vendor, EnvCredentials(), budget=10_000)
    assert detail["required_one"] == list(_PARTICLE_IDS)


@pytest.mark.parametrize("names", [["sponsor_id", "unknown"], ["sponsor_id", "sponsor_id"]])
def test_required_one_names_distinct_declared_inputs(names: list[str]) -> None:
    endpoint = builtin_catalog().endpoint("particle.podcasts.advertising.timeseries")
    with pytest.raises(ValidationError, match="required_one must name distinct declared inputs"):
        VendorEndpoint.model_validate(endpoint.model_dump(by_alias=True) | {"required_one": names})


def test_required_one_and_required_any_cannot_both_be_declared() -> None:
    endpoint = builtin_catalog().endpoint("particle.podcasts.advertising.timeseries")
    with pytest.raises(ValidationError, match="use either required_any or required_one"):
        VendorEndpoint.model_validate(endpoint.model_dump(by_alias=True) | {"required_any": list(_PARTICLE_IDS)})


@pytest.mark.parametrize(
    "endpoint_id",
    [
        "flickr.places.get_children_with_photos_public",
        "flickr.places.get_info",
        "flickr.places.get_shape_history",
        "flickr.places.tags_for_place",
        "particle.podcasts.advertising.timeseries",
    ],
)
def test_documented_lookup_examples_pass_planning(endpoint_id: str) -> None:
    catalog = builtin_catalog()
    endpoint = catalog.endpoint(endpoint_id)
    example = python_call(endpoint)
    assert example is not None
    call = ast.parse(example, mode="eval").body
    assert isinstance(call, ast.Call)
    params = ast.literal_eval(call.args[1])
    plan_endpoint(catalog.vendor(endpoint.vendor), endpoint, params)
