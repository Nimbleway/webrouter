"""Request planning for the shipped deps.dev version query."""

import pytest

from scripts.data_api_page import python_call
from web_router.exceptions import MissingParameterError
from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.plan import plan_endpoint

_ENDPOINT = "deps-dev.versions.query"
_HASH = {"hash_type": "SHA1", "hash_value": "AAAAAAAAAAAAAAAAAAAAAAAAAAA="}
_KEY = {"system": "NPM", "name": "react", "version": "18.2.0"}
_WIRE = {
    "hash_type": "hash.type",
    "hash_value": "hash.value",
    "system": "versionKey.system",
    "name": "versionKey.name",
    "version": "versionKey.version",
}


@pytest.mark.parametrize("params", [{}, {"name": ""}, {"hash_type": "SHA1"}])
def test_version_query_requires_a_selector(params: dict[str, str]) -> None:
    catalog = builtin_catalog()
    with pytest.raises(MissingParameterError, match="requires at least one"):
        plan_endpoint(catalog.vendor("deps-dev"), catalog.endpoint(_ENDPOINT), params)


@pytest.mark.parametrize("params", [{key: value} for key, value in _KEY.items()] + [_HASH, _KEY, {**_HASH, **_KEY}])
def test_version_query_preserves_supplied_selectors(params: dict[str, str]) -> None:
    catalog = builtin_catalog()
    plan = plan_endpoint(catalog.vendor("deps-dev"), catalog.endpoint(_ENDPOINT), params)
    assert plan.path == "/v3/query"
    assert dict(plan.query) == {_WIRE[key]: value for key, value in params.items()}


def test_version_query_example_uses_a_documented_version_key() -> None:
    endpoint = builtin_catalog().endpoint(_ENDPOINT)
    assert python_call(endpoint) == f'router.call_data_api("{_ENDPOINT}", {_KEY!r})'
