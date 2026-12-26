"""A live view ends whatever becomes of its page and its viewer."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from typing import Any

import pytest

from web_router_gateway.browser_worker import view
from web_router_gateway.browser_worker.control import Control


async def test_a_view_of_a_page_that_never_answers_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(*_: Any) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(view, "STOP_SECONDS", 0.01)
    async with asyncio.timeout(5):
        await view._stop(SimpleNamespace(send=never), asyncio.create_task(never()))  # type: ignore[arg-type]


async def test_a_view_whose_connection_is_ended_by_the_worker_shows_no_more() -> None:
    began, ended = asyncio.Event(), asyncio.Event()

    async def show(_page: Any) -> None:
        began.set()
        try:
            await asyncio.Event().wait()
        finally:
            ended.set()

    control = Control(SimpleNamespace(page=object()))  # type: ignore[arg-type]
    control._holder = "person"
    connection = asyncio.create_task(control.view(show))
    await began.wait()
    connection.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await connection
    async with asyncio.timeout(5):
        await ended.wait()
