"""The MCP tools' arguments: the vendor's name, the goal ``web_run`` takes, and the refusal of an unknown one."""

from __future__ import annotations

from typing import Any, get_args

from web_router.types_decision import OptimizeFor

MCP_ARG_VENDOR = "vendor"
"""The argument a tool lists for the backend to use. ``provider``, its older name, is still taken, unlisted."""

MCP_MSG_UNKNOWN_ARGUMENTS = "{tool} does not take {names}, so nothing was run. It takes: {allowed}."
MCP_NO_ARGUMENTS = "no arguments"
"""An argument the tool does not declare -- a typo, a guessed option -- refused rather than dropped."""

MCP_OPTIMIZE_FOR_PROPERTY: dict[str, Any] = {
    "type": "string",
    "enum": list(get_args(OptimizeFor)),
    "description": "What to put first.",
}
