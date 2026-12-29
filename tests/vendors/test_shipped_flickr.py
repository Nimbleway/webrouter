"""Flickr group pools can be listed with or without a contributor filter."""

from __future__ import annotations

import pytest

from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.plan import plan_endpoint


@pytest.mark.parametrize(
    "filters",
    [{}, {"user_id": "8623220@N02"}, {"tags": "street photography"}],
    ids=["full-pool", "by-contributor", "by-tag"],
)
def test_group_pool_query_preserves_optional_filters(filters: dict[str, str]) -> None:
    catalog = builtin_catalog()
    endpoint = catalog.endpoint("flickr.groups.pools.get_photos")
    params = {"method": "flickr.groups.pools.getPhotos", "group_id": "34427469792@N01", **filters}

    plan = plan_endpoint(catalog.vendor("flickr"), endpoint, params)

    assert dict(plan.query) == params
