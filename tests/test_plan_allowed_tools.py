"""``plan(allowed_tools=)``: the router is offered only the methods named, sync and async alike."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.plan_helpers import PROMPT, URL, called_fixture, chooser  # noqa: F401  (fixture)
from tests.routing_helpers import wr
from web_router import AsyncWebRouter, Plan, WebRouter


def _plan(cls: type, router: Any, **kwargs: Any) -> Plan:
    planned = wr(cls, router=router).plan(PROMPT, **kwargs)
    return asyncio.run(planned) if cls is AsyncWebRouter else planned  # type: ignore[no-any-return]


@pytest.mark.usefixtures("called")
@pytest.mark.parametrize("cls", [WebRouter, AsyncWebRouter], ids=["sync", "async"])
def test_a_prompt_that_plans_extract_plans_search_when_only_search_is_allowed(cls: type) -> None:
    control = _plan(cls, chooser("extract"))
    assert (control.tool, control.params) == ("extract", {"urls": [URL]})

    router = chooser("extract")
    plan = _plan(cls, router, allowed_tools={"search"})

    assert {c.tool for c in router.seen[0].candidates} == {"search"}
    assert plan.tool == "search"


@pytest.mark.usefixtures("called")
@pytest.mark.parametrize("cls", [WebRouter, AsyncWebRouter], ids=["sync", "async"])
def test_a_method_pinned_outside_allowed_tools_is_refused(cls: type) -> None:
    with pytest.raises(ValueError, match="allowed_tools leaves out"):
        _plan(cls, None, tool="extract", allowed_tools={"search"})
