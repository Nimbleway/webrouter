"""The limit on the data API endpoints found is a count of 1 or more, never a slice bound.

The matches were cut with ``found[:limit]``, so ``limit=-1`` returned every match but the last and ``limit=0``
returned none: a caller who meant "no limit" lost a match without a word, and an empty list read as "nothing
matches". Both are refused before the catalog is searched, as ``search`` refuses ``max_results=0``.
"""

from __future__ import annotations

from typing import Any

import pytest

from web_router import AsyncWebRouter, InvalidParameterError, WebRouter
from web_router.constants_vendors import VENDOR_FIND_LIMIT
from web_router.constants_vendors_mcp import MCP_TOOL_VENDORS
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools
from web_router.vendors.catalog import get_catalog

_QUERY = "ads"
"""Matches more endpoints of the shipped catalog than the default limit, so a cut shows."""


@pytest.fixture
def every_match() -> list[str]:
    found = [endpoint.id for endpoint in get_catalog().find(_QUERY)]
    assert len(found) > VENDOR_FIND_LIMIT
    return found


@pytest.mark.parametrize("limit", [0, -1, 1.5, True])
def test_a_limit_that_is_not_a_count_is_refused_not_sliced(every_match: list[str], limit: Any) -> None:
    with WebRouter() as router, pytest.raises(InvalidParameterError) as refused:
        router.find_data_api_endpoints(_QUERY, limit=limit)

    assert refused.value.field == "limit"
    assert repr(limit) in str(refused.value) and "1 or more" in str(refused.value)


_PASTED = "made-up-secret-for-this-test-0000"
"""Made up: what a caller could pass as ``limit`` by mistake. No key prefix: the credential scan reads tests too."""


def test_a_refused_limit_that_is_not_a_number_is_named_by_type_never_repeated() -> None:
    with WebRouter() as router, pytest.raises(InvalidParameterError) as refused:
        router.find_data_api_endpoints(_QUERY, limit=_PASTED)  # type: ignore[arg-type]

    assert refused.value.field == "limit"
    assert _PASTED not in str(refused.value) and _PASTED not in refused.value.reason
    assert "type str" in refused.value.reason and "1 or more" in refused.value.reason


class _PastedRepr(int):
    """A whole number whose ``repr`` is the made-up secret, as a subclass is free to make it."""

    def __repr__(self) -> str:
        return _PASTED


def test_a_refused_number_of_a_subclass_is_named_by_type_not_by_its_own_repr() -> None:
    with WebRouter() as router, pytest.raises(InvalidParameterError) as refused:
        router.find_data_api_endpoints(_QUERY, limit=_PastedRepr(0))

    assert refused.value.field == "limit"
    assert _PASTED not in str(refused.value) and _PASTED not in refused.value.reason


def test_a_count_still_caps_the_matches_best_first(every_match: list[str]) -> None:
    with WebRouter() as router:
        assert [endpoint.id for endpoint in router.find_data_api_endpoints(_QUERY, limit=1)] == every_match[:1]
        assert [endpoint.id for endpoint in router.find_data_api_endpoints(_QUERY, limit=3)] == every_match[:3]
        assert [endpoint.id for endpoint in router.find_data_api_endpoints(_QUERY)] == every_match[:VENDOR_FIND_LIMIT]
        past_the_end = router.find_data_api_endpoints(_QUERY, limit=len(every_match) + 50)
        assert [endpoint.id for endpoint in past_the_end] == every_match


@pytest.fixture
async def tools() -> Any:
    session = WebRouterTools(AsyncWebRouter())
    yield session
    await session.aclose()


@pytest.mark.parametrize("limit", [0, -1])
async def test_the_data_apis_tool_refuses_it_with_an_error_the_model_can_act_on(
    tools: WebRouterTools, limit: int
) -> None:
    # No query and no vendor: the tool lists the vendors, so the catalog never sees the limit and cannot refuse it.
    result = await call_tool(tools, MCP_TOOL_VENDORS, {"limit": limit})

    assert result.is_error, "the vendors would be listed and the bad limit passed over without a word"
    assert "'limit'" in result.content[0].text and "1 or more" in result.content[0].text
    assert str(limit) in result.content[0].text


async def test_the_data_apis_tool_still_takes_a_count(tools: WebRouterTools, every_match: list[str]) -> None:
    found = await tools.call(MCP_TOOL_VENDORS, {"query": _QUERY, "limit": 2})

    assert [row["endpoint"] for row in found["endpoints"]] == every_match[:2]
