"""Policy hooks: the messages every hook shares, whichever service it asks."""

from __future__ import annotations

POLICY_PAGE_FIELD = "page_text"
"""Where an MCP browser tool's page text rides in the response a hook checks, as one item of its own."""
POLICY_NO_REASON = "no reason given"
POLICY_EVERY_PAGE_REMOVED = "every page was removed"
POLICY_PART_REMOVED = "part of this result was removed"

MSG_POLICY_BLOCKED = "Blocked by your organization's policy: {reason}. Don't retry or reword; tell the user."
MSG_POLICY_REMOVED = "Removed by your organization's policy: {reason}"
MSG_POLICY_PAGE_REMOVED = "The page text was removed by your organization's policy."
MSG_POLICY_UNAVAILABLE = "Refused: the policy service did not answer ({reason}). Try again later."
LOG_POLICY_FAIL_OPEN = "The policy service did not answer, so the call goes through: %s"
