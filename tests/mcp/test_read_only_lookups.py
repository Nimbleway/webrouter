"""``WEB_ROUTER_MCP_READ_ONLY=lookups``: ``search`` and ``extract`` stay read-only with a paid backend."""

from __future__ import annotations

import pytest

from web_router.constants import ENV_EXA_API_KEY, MCP_TOOL_ANSWER, MCP_TOOL_EXTRACT, MCP_TOOL_SEARCH
from web_router.constants_mcp_lookups import ENV_MCP_READ_ONLY, MCP_READ_ONLY_LOOKUPS
from web_router.exceptions import ConfigurationError
from web_router.mcp.tools import WebRouterTools


@pytest.fixture(autouse=True)
def paid_backend(no_keys: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_EXA_API_KEY, "x")


def _read_only() -> dict[str, bool]:
    return {
        tool.name: bool(tool.annotations and tool.annotations.read_only_hint) for tool in WebRouterTools().list_tools()
    }


def test_by_default_a_paid_backend_takes_the_hint_from_both() -> None:
    hints = _read_only()

    assert not hints[MCP_TOOL_SEARCH] and not hints[MCP_TOOL_EXTRACT]


def test_lookups_changes_the_hint_of_these_two_and_of_no_other_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    before = _read_only()
    monkeypatch.setenv(ENV_MCP_READ_ONLY, MCP_READ_ONLY_LOOKUPS)
    hints = _read_only()

    assert hints == {**before, MCP_TOOL_SEARCH: True, MCP_TOOL_EXTRACT: True}
    assert not hints[MCP_TOOL_ANSWER]


def test_a_value_it_does_not_take_stops_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_READ_ONLY, "yes")

    with pytest.raises(ConfigurationError, match=ENV_MCP_READ_ONLY):
        WebRouterTools()
