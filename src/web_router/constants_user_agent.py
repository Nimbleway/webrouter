"""How WebRouter names itself to the backends it calls, kept apart so :mod:`web_router.constants` does not grow."""

from __future__ import annotations

from typing import Final

from web_router._version import __version__

USER_AGENT_HEADER: Final = "User-Agent"

WEB_ROUTER_USER_AGENT: Final = f"webrouter/{__version__}"
"""The ``User-Agent`` every outbound provider and vendor call sends, so each backend can tell WebRouter traffic apart.

Never laid over one the caller or a vendor's catalog entry sets; a backend that requires its own format keeps it.
"""

MSG_USER_AGENT_NOT_SET: Final = "Could not set the WebRouter User-Agent: %s has no %r; its calls go out without it."
