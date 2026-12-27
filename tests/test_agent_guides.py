"""The agent skill and the baseline agent prompt keep up with the MCP server's tools.

Both teach an agent the MCP tools by name; a tool added to the server and left out of either is one the agent
never learns to use well. A tool may stay out of a guide only by being listed in :data:`UNNAMED`, with a reason.
The shorter Cursor rule names only some tools, and every tool it names must still exist.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from web_router.constants_mcp_hints import MCP_TOOL_HINTS

ROOT = Path(__file__).resolve().parent.parent
GUIDES = (ROOT / "skills" / "web-router" / "SKILL.md", ROOT / "docs" / "agent-prompt.mdx")

UNNAMED: dict[str, str] = {}
"""Tools a guide may leave out, each with why. Empty: every tool is worth a line."""


@pytest.mark.parametrize("guide", GUIDES, ids=lambda path: path.name)
def test_every_mcp_tool_is_named_in_the_guide(guide: Path) -> None:
    words = set(re.findall(r"[a-z_]+", guide.read_text(encoding="utf-8")))
    missing = sorted(set(MCP_TOOL_HINTS) - words - set(UNNAMED))
    assert not missing, f"{guide.relative_to(ROOT)} never names {missing}; add them or list them in UNNAMED"


def test_the_skip_list_names_only_real_tools() -> None:
    assert set(UNNAMED) <= set(MCP_TOOL_HINTS)


CURSOR_RULE = ROOT / "rules" / "web-router.mdc"
RULE_FIELDS = {"handle", "failures", "documents", "provider", "profile_alias", "local", "unlock"}
"""Backticked words in the Cursor rule that name a result field, an argument or its value, not a tool."""


def test_the_cursor_rule_names_only_real_tools() -> None:
    # The rule is a short subset of the skill, so it need not name every tool; a renamed tool must not linger in it.
    named = set(re.findall(r"`([a-z_]+)`", CURSOR_RULE.read_text(encoding="utf-8")))
    stale = sorted(named - set(MCP_TOOL_HINTS) - RULE_FIELDS)
    assert not stale, f"rules/web-router.mdc names {stale}, which are not MCP tools; rename them or add to RULE_FIELDS"


def test_the_cursor_rule_has_a_description() -> None:
    # Cursor reads `description` to decide when to attach an Agent Requested rule; without it the rule never loads.
    text = CURSOR_RULE.read_text(encoding="utf-8")
    front = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert front, "rules/web-router.mdc must start with a --- frontmatter block"
    line = re.search(r"^description:(.*)$", front.group(1), re.MULTILINE)
    assert line and line.group(1).strip().strip("\"'").strip(), "its frontmatter needs a non-empty description"
