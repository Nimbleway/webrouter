"""Over the real stdio pipe: the tools list ``vendor``, and still take the unlisted ``provider``."""

from __future__ import annotations

from tests.mcp.test_stdio import _session
from web_router.constants import MCP_TOOL_SEARCH


async def test_the_unlisted_provider_name_still_passes_the_protocol() -> None:
    """The schema allows no extra property and lists only ``vendor``; a call sending ``provider`` must still arrive."""
    async with _session() as session:
        await session.list_tools()
        for name in ("vendor", "provider"):
            result = await session.call_tool(MCP_TOOL_SEARCH, {"query": "q", name: "nobody"})
            assert result.is_error and "'nobody'" in result.content[0].text
