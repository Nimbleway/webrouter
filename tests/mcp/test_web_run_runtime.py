"""One ``web_run`` call to the next: a throttled backend is left alone, and one that hangs gives way in time."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tests.mcp.conftest import MEMBERS, URL, data_driven, ok_on
from tests.test_cooldown import _throttle
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.registry import get_extract_provider_class
from web_router.routing import _forms
from web_router.types import ExtractRequest, ExtractResponse

Reader = Callable[[Any, ExtractRequest, list[str]], Awaitable[ExtractResponse]]


@pytest.fixture(autouse=True)
def unhurried_router(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stall on a busy runner must not time the router out: a page read then falls back to a search."""
    monkeypatch.setattr(_forms, "ROUTER_TIMEOUT_S", 5.0)


def _first_reads_as(monkeypatch: pytest.MonkeyPatch, reader: Reader) -> None:
    monkeypatch.setattr(get_extract_provider_class(MEMBERS[0]), "_aextract", reader)


@pytest.mark.usefixtures("members")
@pytest.mark.parametrize("status", [429, 402])
async def test_a_throttled_reader_is_not_asked_by_the_next_web_run(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    asked = []

    async def refuses(self: Any, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        asked.append(urls)
        raise _throttle(status)

    _first_reads_as(monkeypatch, refuses)
    tools = data_driven()
    for page in ("one", "two"):
        answer = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt=f"Read {URL}/{page}")
        assert answer["provider"] == MEMBERS[1]
    assert asked == [[f"{URL}/one"]]


@pytest.mark.usefixtures("members")
async def test_a_reader_that_hangs_gives_way_within_the_callers_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    async def hangs(self: Any, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        await asyncio.sleep(30)
        raise AssertionError("the read was not cut off")

    _first_reads_as(monkeypatch, hangs)
    answer = await ok_on(data_driven(), MCP_TOOL_WEB_RUN, prompt=f"Read {URL}", time_limit_s=0.4)
    assert answer["provider"] == MEMBERS[1]
