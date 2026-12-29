"""``webrouter-gateway up``: the data and admin listeners, each in its own socket."""

from __future__ import annotations

from web_router_gateway.server.bind import check_binds

__all__ = ["check_binds"]
