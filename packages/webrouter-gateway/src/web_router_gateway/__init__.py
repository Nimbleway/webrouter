"""The WebRouter Gateway: a self-hosted REST and MCP endpoint in front of the ``web_router`` library.

A separate distribution, ``webrouter-gateway``. It uses only the library's public API, and the
library never imports it; the reuse boundary is written down in the package's ``README.md``.
"""

from __future__ import annotations

from web_router_gateway._version import __version__

__all__ = ["__version__"]
