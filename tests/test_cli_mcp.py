"""``webrouter mcp``: the MCP server under the package's own command, for the MCP Registry."""

from __future__ import annotations

import json

import pytest

from web_router.cli import run
from web_router.constants_cli import EXIT_CONFIG, EXIT_OK


def test_mcp_runs_the_mcp_server_with_its_own_flags(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``webrouter mcp`` is ``web-router-mcp``: the MCP Registry starts a PyPI server by the package's command name."""
    seen: list[list[str]] = []
    monkeypatch.setattr("web_router.mcp_cli.serve", lambda argv: seen.append(list(argv)))
    assert run(["mcp", "--transport", "http", "--port", "9001"]) == EXIT_OK
    assert seen == [["--transport", "http", "--port", "9001"]]
    assert capsys.readouterr() == ("", "")  # stdout belongs to the MCP protocol, so no JSON envelope


def test_mcp_with_a_bad_server_setting_is_a_setup_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A setting that stops the server, such as a budget of zero or less, is the JSON envelope and status 3."""
    monkeypatch.setenv("WEB_ROUTER_MCP_MAX_COST_USD", "-1")
    assert run(["mcp"]) == EXIT_CONFIG
    out, err = capsys.readouterr()
    assert out == ""
    error = json.loads(err)["error"]
    assert error["type"] == "ConfigurationError"
    assert "WEB_ROUTER_MCP_MAX_COST_USD" in error["message"]
