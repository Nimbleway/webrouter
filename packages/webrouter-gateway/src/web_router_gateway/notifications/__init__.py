"""Budget alerts to Slack and webhooks, sent from committed spend by a background task no request waits for."""

from __future__ import annotations

from web_router_gateway.notifications.destinations import OpenDestination, open_destinations
from web_router_gateway.notifications.worker import send_alerts

__all__ = ["OpenDestination", "open_destinations", "send_alerts"]
