"""Whether ``search`` and ``extract`` keep their read-only hint once a paid backend is configured."""

from __future__ import annotations

from typing import Final

ENV_MCP_READ_ONLY: Final = "WEB_ROUTER_MCP_READ_ONLY"
"""Which tools carry MCP's ``readOnlyHint``: ``free`` (only what bills nothing) or ``lookups``."""

MCP_READ_ONLY_FREE: Final = "free"
MCP_READ_ONLY_LOOKUPS: Final = "lookups"
"""``search`` and ``extract`` too, whatever they bill: they change nothing the user owns, and a client that runs
read-only tools side by side then runs these side by side. The same client may stop asking before a billed call."""
