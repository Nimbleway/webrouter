"""Region filters on the shipped Jobs API search endpoint."""

import pytest

from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.plan import plan_endpoint


@pytest.mark.parametrize(
    "params",
    [
        {"state": "TX", "city": "Austin"},
        {"country": "CA", "province": "BC,ON"},
        {"country": "GB", "region": "ENG"},
        {"country": "AU", "region": "NSW"},
        {"country": "DE", "region": "BY"},
    ],
)
def test_job_search_preserves_regional_filters(params: dict[str, str]) -> None:
    catalog = builtin_catalog()
    plan = plan_endpoint(catalog.vendor("thejobsapi"), catalog.endpoint("thejobsapi.jobs.search"), params)
    assert dict(plan.query) == params
