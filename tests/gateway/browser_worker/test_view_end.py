"""A live view ends whatever becomes of its page and its viewer."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from typing import Any

import pytest
from playwright.async_api import Error

from web_router_gateway.browser_worker import view
from web_router_gateway.browser_worker.control import Control
from web_router_gateway.browser_worker.dialogs import Dialogs
from web_router_gateway.browser_worker.typed import Typed


async def test_a_view_of_a_page_that_never_answers_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(*_: Any) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(view, "STOP_SECONDS", 0.01)
    async with asyncio.timeout(5):
        await view._end(SimpleNamespace(send=never))  # type: ignore[arg-type]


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


async def test_a_picture_of_a_tab_no_longer_in_front_is_not_shown() -> None:
    sent: list[bytes] = []

    async def send_bytes(data: bytes) -> None:
        sent.append(data)

    async def nothing(*_: Any) -> None: ...

    page: Any = SimpleNamespace(url="https://example.com/", context=SimpleNamespace(pages=[object()]))
    viewer: Any = SimpleNamespace(send_bytes=send_bytes, send_text=nothing)
    shown = view._View(page, viewer, Typed())
    before, shown._cdp = SimpleNamespace(send=nothing), SimpleNamespace(send=nothing)  # type: ignore[assignment]
    for cdp, data in ((before, "b2xk"), (shown._cdp, "bmV3")):
        picture = {"metadata": {"deviceWidth": 8, "deviceHeight": 6}, "data": data, "sessionId": 1}
        shown._pictures.put_nowait((cdp, picture))  # type: ignore[arg-type]
    sending = asyncio.create_task(shown._send())
    async with asyncio.timeout(5):
        while not sent:
            await asyncio.sleep(0)
    sending.cancel()
    assert sent == [b"new"]


async def test_a_tab_that_closes_as_it_is_shown_does_not_end_the_view_and_the_page_itself_does() -> None:
    async def new_cdp_session(_page: Any) -> None:
        raise Error("it closed")

    context: Any = SimpleNamespace(new_cdp_session=new_cdp_session, pages=[])
    own, tab = (SimpleNamespace(context=context, is_closed=lambda: True) for _ in range(2))
    context.pages = [own, tab]
    shown = view._View(own, SimpleNamespace(), Typed())  # type: ignore[arg-type]
    following = asyncio.create_task(shown._follow())
    await asyncio.sleep(0.01)
    assert not following.done()
    context.pages.remove(tab)
    shown._tabs.set()
    with pytest.raises(Error):
        async with asyncio.timeout(5):
            await following


async def test_a_tab_a_page_opened_is_in_front_however_the_browser_lists_them() -> None:
    async def none(_page: Any) -> None:
        raise Error("it closed")

    context: Any = SimpleNamespace(new_cdp_session=none)
    own, tab = (SimpleNamespace(context=context, is_closed=lambda: True) for _ in range(2))
    context.pages = [tab, own]
    shown = view._View(own, SimpleNamespace(), Typed())  # type: ignore[arg-type]
    following = asyncio.create_task(shown._follow())
    await asyncio.sleep(0.01)
    following.cancel()
    assert shown._front is tab


async def test_a_question_of_a_page_that_closed_is_gone() -> None:
    page, other = SimpleNamespace(url="a"), SimpleNamespace(url="b")
    dialogs = Dialogs(lambda _what=None: None)
    for of in (page, other):
        dialogs.opened(SimpleNamespace(page=of, type="alert", message=str(of is page), default_value="a" * 10_001))  # type: ignore[arg-type]
    dialogs.forget(page)  # type: ignore[arg-type]
    assert dialogs.first == {"id": 2, "url": "b", "kind": "alert", "message": "False", "text": "a" * 10_000}


@pytest.mark.parametrize(("size", "done"), [((0, 0), []), ((8, 6), ["Input.insertText"])])
async def test_what_a_person_does_before_they_see_the_tab_is_not_done(size: tuple[int, int], done: list[str]) -> None:
    did: list[str] = []
    messages = [
        {"type": "websocket.receive", "text": '{"type": "paste", "tab": 1, "text": "a"}'},
        {"type": "websocket.disconnect"},
    ]

    async def receive() -> dict[str, str]:
        return messages.pop(0)

    async def send(method: str, _given: Any) -> None:
        did.append(method)

    shown = view._View(SimpleNamespace(), SimpleNamespace(receive=receive), Typed())  # type: ignore[arg-type]
    shown._cdp, shown._tab, shown._size = SimpleNamespace(send=send), 1, size  # type: ignore[assignment]
    await shown._do()
    assert did == done
