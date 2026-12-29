"""Cloud browser sessions: opened with the Gateway's credentials, held to its budgets, and ended by it."""

from __future__ import annotations

from web_router_gateway.browser.session import Session
from web_router_gateway.browser.table import Browsers

__all__ = ["Browsers", "Session"]
