"""What a person typed is kept out of what the agent reads, whatever the page does meanwhile."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from playwright.async_api import Error

from web_router.exceptions import BrowserActionError
from web_router.types_page import PageState
from web_router_gateway.browser_worker import typed as typed_module
from web_router_gateway.browser_worker.typed import Typed


class Frame:
    """A frame that holds one field, and stops answering, or is gone, once it was asked for ``last``."""

    url = "https://example.com/"

    def __init__(self, last: str, gone: bool) -> None:
        self._last, self._gone, self._ends, self.disposed = last, gone, last == "", 0

    async def evaluate(self, script: str, argument: Any = None) -> Any:
        if self._ends and self._gone:
            raise Error("Frame was detached")
        if self._ends:
            await asyncio.Event().wait()
        self._ends = script == self._last
        return ["a text"]

    async def evaluate_handle(self, script: str) -> Any:
        await self.evaluate(script)
        return self

    async def dispose(self) -> None:
        self.disposed += 1


@pytest.mark.parametrize("gone", [False, True])
async def test_a_frame_that_is_gone_or_does_not_answer_holds_nothing_up(
    monkeypatch: pytest.MonkeyPatch, gone: bool
) -> None:
    monkeypatch.setattr(typed_module, "STOP_SECONDS", 0.05)
    monkeypatch.setattr(typed_module, "MARK_SECONDS", 0.05)

    def page(last: str) -> Any:
        one = SimpleNamespace(frames=[Frame(last, gone)])
        one.context = SimpleNamespace(pages=[one])
        return one

    async with asyncio.timeout(5):
        await Typed().unwatch(page(""))
        await Typed().mark(page(""))
        async with Typed().covered(page(typed_module.COVER_JS)):
            pass


async def test_a_page_need_not_keep_the_fields_it_was_asked_about() -> None:
    frame = Frame("nothing", gone=False)
    await Typed().mark(SimpleNamespace(frames=[frame]))  # type: ignore[arg-type]
    assert frame.disposed == 1


async def test_it_is_kept_out_of_results_and_errors() -> None:
    typed = Typed()
    typed.texts.note("a", "joe@example.com")

    async def fails() -> Any:
        raise BrowserActionError("local", "id", "goto", "no answer from /?u=joe%40example.com")

    async def works() -> PageState:
        return PageState(url="https://example.com/?u=joe%40example.com", title="Hello joe@example.com", status_code=200)

    with pytest.raises(BrowserActionError) as raised:
        await typed.hiding(fails())
    result = await typed.hiding(works())

    assert raised.value.detail == "no answer from /?u=(hidden)"
    assert result == PageState(url="https://example.com/?u=(hidden)", title="Hello (hidden)", status_code=200)
