"""Validate the shipped reference lookup selectors and their generated examples."""

from __future__ import annotations

import ast
from itertools import combinations

import pytest

from scripts.data_api_page import python_call
from web_router.exceptions import MissingParameterError, UnsupportedParameterError
from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.plan import plan_endpoint

_PAGE_PROPERTIES = (
    "extracts",
    "revisions",
    "info",
    "categories",
    "links",
    "images",
    "langlinks",
    "pageimages",
    "pageprops",
    "coordinates",
    "mapdata",
)
_PAGE_LOOKUPS = (
    *(f"pages.{name}" for name in _PAGE_PROPERTIES),
    "categories.info",
    "files.info",
)
_TITLE_OR_ID = {"titles": "File:Albert Einstein Head.jpg", "pageids": "925243"}


@pytest.mark.parametrize(
    ("endpoint_id", "selectors"),
    [
        *(
            (f"{vendor}.{endpoint}", _TITLE_OR_ID)
            for vendor in ("wikimedia-commons", "wikivoyage")
            for endpoint in _PAGE_LOOKUPS
        ),
        *(
            (f"wikimedia-commons.files.{operation}", _TITLE_OR_ID)
            for operation in ("videoinfo", "global_usage", "usage")
        ),
        *(
            (f"{vendor}.geo.search", {"gscoord": "48.85|2.29", "gspage": "Paris", "gsbbox": "48.86|2.28|48.85|2.30"})
            for vendor in ("wikimedia-commons", "wikivoyage")
        ),
        *(
            (f"{vendor}.categories.members", {"cmtitle": "Category:France", "cmpageid": "123"})
            for vendor in ("wikimedia-commons", "wikivoyage")
        ),
        ("wikimedia-commons.files.image_usage", {"iutitle": "File:Albert Einstein Head.jpg", "iupageid": "925243"}),
    ],
)
def test_lookup_requires_exactly_one_source(endpoint_id: str, selectors: dict[str, str]) -> None:
    catalog = builtin_catalog()
    endpoint = catalog.endpoint(endpoint_id)
    vendor = catalog.vendor(endpoint.vendor)
    fixed = {name: param.example for name, param in endpoint.params.items() if param.required}

    with pytest.raises(MissingParameterError, match="requires exactly one"):
        plan_endpoint(vendor, endpoint, fixed)
    for first, second in combinations(selectors, 2):
        with pytest.raises(UnsupportedParameterError, match="accepts only one"):
            plan_endpoint(vendor, endpoint, {**fixed, first: selectors[first], second: selectors[second]})
    for name, value in selectors.items():
        assert (name, value) in plan_endpoint(vendor, endpoint, {**fixed, name: value}).query


@pytest.mark.parametrize(
    ("endpoint_id", "alternatives"),
    [
        (
            "google-fact-check.claims.search",
            ({"query": "moon landing"}, {"reviewPublisherSiteFilter": "politifact.com"}),
        ),
        (
            "wikimedia-commons.entities.get",
            ({"ids": "M925243"}, {"sites": "commonswiki", "titles": "File:Albert Einstein Head.jpg"}),
        ),
        (
            "wikimedia-commons.entities.claims",
            ({"entity": "M925243"}, {"claim": "M925243$D8404CDA-25E4-4334-AF13-A3290BCD9C0F"}),
        ),
    ],
)
def test_lookup_allows_each_alternative_and_their_combination(
    endpoint_id: str, alternatives: tuple[dict[str, str], dict[str, str]]
) -> None:
    catalog = builtin_catalog()
    endpoint = catalog.endpoint(endpoint_id)
    vendor = catalog.vendor(endpoint.vendor)
    fixed = {name: param.example for name, param in endpoint.params.items() if param.required}

    with pytest.raises(MissingParameterError, match="requires at least one"):
        plan_endpoint(vendor, endpoint, fixed)
    left, right = alternatives
    for supplied in (left, right, left | right):
        assert supplied.items() <= dict(plan_endpoint(vendor, endpoint, fixed | supplied).query).items()


@pytest.mark.parametrize("vendor_id", ["google-fact-check", "wikimedia-commons", "wikivoyage"])
def test_generated_lookup_examples_plan(vendor_id: str) -> None:
    vendor = builtin_catalog().vendor(vendor_id)
    for endpoint in vendor.endpoints:
        if endpoint.required_one or endpoint.required_any:
            example = python_call(endpoint)
            assert example is not None
            call = ast.parse(example, mode="eval").body
            assert isinstance(call, ast.Call)
            plan_endpoint(vendor, endpoint, ast.literal_eval(call.args[1]))
