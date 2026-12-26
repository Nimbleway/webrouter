"""Which page a new connection drives, and what is kept to stop its frames with."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.gateway.browser_worker.conftest import FakeHandle
from web_router_gateway.browser_worker import link as link_module
from web_router_gateway.browser_worker.link import Link
from web_router_gateway.browser_worker.quiet import Brake


def tab(target: str) -> Any:
    return SimpleNamespace(target=target, context=None)


def connection(*tabs: Any) -> Any:
    """The first of ``tabs``, as a connection that lists them in this order has it."""

    async def session(page: Any) -> Any:
        return AsyncMock(send=AsyncMock(return_value={"targetInfo": {"targetId": page.target}}))

    context = SimpleNamespace(pages=list(tabs), new_cdp_session=session)
    for one in tabs:
        one.context = context
    return tabs[0]


async def test_every_connection_drives_the_page_the_session_began_on() -> None:
    lost: list[str] = []
    link = Link(FakeHandle(), lambda: lost.append("lost"))  # type: ignore[arg-type]
    began = connection(tab("shop"))
    assert await link._driven(began) is began

    shop = tab("shop")
    assert await link._driven(connection(tab("popup"), shop)) is shop
    with pytest.raises(LookupError):
        await link._driven(connection(tab("popup")))
    assert lost == ["lost"]


async def test_only_the_other_tabs_are_closed_for_not_answering(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Any] = []
    monkeypatch.setattr(link_module, "close_if_stuck", AsyncMock(side_effect=asked.append))
    link = Link(FakeHandle(), lambda: None)  # type: ignore[arg-type]
    popup = tab("popup")
    link.page = connection(tab("shop"), popup)
    await link._close_stuck()
    assert asked == [popup]


@pytest.mark.parametrize("gone", [False, True])
async def test_a_frame_that_loads_again_or_goes_leaves_no_old_way_to_stop_it(gone: bool) -> None:
    page, frame, first, second = MagicMock(), MagicMock(), AsyncMock(), AsyncMock()
    page.context.new_cdp_session = AsyncMock(side_effect=[first, second])
    frame.is_detached.return_value = False
    brake = Brake(page)
    brake._navigated(frame)
    await asyncio.gather(*brake._opening)
    frame.is_detached.return_value = gone
    brake._navigated(frame)
    await asyncio.gather(*brake._opening)

    first.detach.assert_awaited_once()
    assert brake._sessions == ({} if gone else {frame: second})
