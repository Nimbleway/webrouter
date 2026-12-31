"""Within a page read's time limit, a reader that hangs leaves the next one time to answer."""

from __future__ import annotations

import pytest

from tests.mcp.conftest import MEMBERS
from tests.mcp.test_read_limit import _hangs, _page, _read, _readers
from web_router.mcp import read_limit
from web_router.routing import _forms


@pytest.mark.usefixtures("members")
@pytest.mark.parametrize("hanging", [1, 2])
async def test_readers_that_hang_leave_the_next_one_time_within_the_read_limit(
    monkeypatch: pytest.MonkeyPatch, hanging: int
) -> None:
    monkeypatch.setattr(_forms, "ROUTER_TIMEOUT_S", 5.0)
    readers = [_hangs] * hanging + [_page("text")] * (len(MEMBERS) - hanging)
    tools = _readers(monkeypatch, *readers)
    monkeypatch.setattr(read_limit, "MCP_READ_LIMIT_S", 0.8)
    failed, page = await _read(tools)
    assert not failed, page
    assert page["provider"] == MEMBERS[hanging]
