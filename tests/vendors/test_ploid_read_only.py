"""Ploid's people search stays a read: nothing in the entry can make Ploid save a People Set."""

from __future__ import annotations

import pytest

from web_router.exceptions import UnsupportedParameterError
from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.plan import plan_endpoint

_SEARCH = "ploid.people.search"


def test_the_entry_takes_no_input_that_saves_a_people_set() -> None:
    params = builtin_catalog().endpoint(_SEARCH).params
    assert not {"num_results", "async", "webhook_url"} & set(params)


@pytest.mark.parametrize("extra", [{"num_results": 500}, {"async": True}])
def test_a_people_set_input_is_refused_before_sending(extra: dict[str, object]) -> None:
    catalog = builtin_catalog()
    with pytest.raises(UnsupportedParameterError):
        plan_endpoint(catalog.vendor("ploid"), catalog.endpoint(_SEARCH), {"query": "engineers", **extra})
