"""A ``web_run`` page read has one time limit, and at it says to use another source; a search has no such limit."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tests.mcp.conftest import MEMBERS, URL, data_driven, ok_on, outcome
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.constants_mcp_router import MCP_READ_LIMIT_S
from web_router.exceptions import ProviderError
from web_router.mcp import read_limit
from web_router.mcp.tools import WebRouterTools
from web_router.providers._deadline import current_deadline
from web_router.registry import get_extract_provider_class
from web_router.types import ExtractedDocument, ExtractRequest, ExtractResponse

Reader = Callable[[Any, ExtractRequest, list[str]], Awaitable[ExtractResponse]]
ANOTHER = "Use another source"
RAW_PDF = "%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + "x" * 200


def _page(content: str) -> Reader:
    async def read(self: Any, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        documents = [ExtractedDocument(url=url, content=content) for url in urls]
        return ExtractResponse(provider=self.name, documents=documents, raw=[{}])

    return read


async def _hangs(self: Any, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
    await asyncio.sleep(30)
    raise AssertionError("the read was not cut off")


async def _refuses(self: Any, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
    raise ProviderError(self.name, "HTTP 503", kind="upstream")


def _readers(monkeypatch: pytest.MonkeyPatch, *readers: Reader) -> WebRouterTools:
    """The members read as ``readers`` do, in chain order, under a limit of 0.3 seconds."""
    monkeypatch.setattr(read_limit, "MCP_READ_LIMIT_S", 0.3)
    for name, reader in zip(MEMBERS, readers, strict=True):
        monkeypatch.setattr(get_extract_provider_class(name), "_aextract", reader)
    return data_driven()


async def _read(tools: WebRouterTools, **arguments: Any) -> tuple[bool, Any]:
    return await asyncio.wait_for(outcome(tools, MCP_TOOL_WEB_RUN, prompt=f"Read {URL}", **arguments), 5)


@pytest.mark.usefixtures("members")
@pytest.mark.parametrize(
    ("arguments", "limit"),
    [
        ({"prompt": f"Read {URL}"}, MCP_READ_LIMIT_S),
        ({"prompt": f"Read {URL}", "time_limit_s": 5}, 5),
        ({"prompt": "who won the 2026 election"}, None),
    ],
)
async def test_only_a_page_read_has_the_limit_and_a_shorter_one_holds(
    monkeypatch: pytest.MonkeyPatch, arguments: dict[str, Any], limit: float | None
) -> None:
    tools, limits = data_driven(), []

    async def run(plan: Any, **_: Any) -> ExtractResponse:
        deadline = current_deadline()
        limits.append(None if deadline is None else deadline.seconds)
        return ExtractResponse(provider="first", documents=[ExtractedDocument(url=URL, content="text")], raw=[{}])

    monkeypatch.setattr(tools.router, "run", run)
    await ok_on(tools, MCP_TOOL_WEB_RUN, **arguments)
    assert limits == [limit]


@pytest.mark.usefixtures("members")
@pytest.mark.parametrize("first", [_hangs, _page(""), _page(RAW_PDF)], ids=["hangs", "blank", "raw-pdf"])
async def test_a_read_the_limit_ends_without_text_sends_the_agent_to_another_source(
    monkeypatch: pytest.MonkeyPatch, first: Reader
) -> None:
    failed, message = await _read(_readers(monkeypatch, first, _hangs, _hangs))
    assert failed
    assert "within 0.3 seconds" in message
    assert ANOTHER in message
    assert message.endswith("(kind=timeout, retryable=false)")


@pytest.mark.usefixtures("members")
async def test_the_callers_own_shorter_limit_is_the_one_named(monkeypatch: pytest.MonkeyPatch) -> None:
    failed, message = await _read(_readers(monkeypatch, _hangs, _hangs, _hangs), time_limit_s=0.1)
    assert failed
    assert "within 0.1 seconds" in message


@pytest.mark.usefixtures("members")
async def test_a_blank_page_every_backend_agrees_on_in_time_is_still_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failed, answer = await _read(_readers(monkeypatch, _page(""), _page(""), _page("")))
    assert not failed, answer


@pytest.mark.usefixtures("members")
async def test_backends_that_refuse_in_time_keep_their_own_error(monkeypatch: pytest.MonkeyPatch) -> None:
    failed, message = await _read(_readers(monkeypatch, _refuses, _refuses, _refuses))
    assert failed
    assert "HTTP 503" in message
    assert ANOTHER not in message
