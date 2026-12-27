"""Post one alert to Slack or a webhook, and tell a rejected alert from a destination that is down.

The address can hold a secret. It stays in a ``SecretStr``, no message names it, and requests go through
httpx's transport because ``httpx.Client`` logs every URL it calls. Redirects are not followed.
"""

from __future__ import annotations

import html
import logging
import threading
from collections.abc import Mapping
from concurrent.futures import Future
from dataclasses import dataclass
from enum import Enum

import httpx
from pydantic import SecretStr

from web_router_gateway.budgets.money import MICROS_PER_DOLLAR
from web_router_gateway.budgets.periods import LIFETIME_START
from web_router_gateway.config.refs import resolve
from web_router_gateway.config.schema_notifications import Notifications
from web_router_gateway.errors import GatewayConfigError

log = logging.getLogger(__name__)

# For each step: connecting, sending and waiting. An alert cut off by a stop is sent after ABANDONED_MS.
TIMEOUT = httpx.Timeout(3.0)
# For the whole request: a slow name lookup, or an answer that arrives a byte at a time, passes every step's limit.
DEADLINE_SECONDS = 10.0
EVENT_THRESHOLD = "budget.threshold_reached"
MSG_SLACK = "WebRouter Gateway: budget {budget_id} reached {percent}% of ${limit:.2f}{period} (${spent:.2f} spent)"
MSG_PERIOD = " in the period that started {period_start}"
MSG_BAD_ADDRESS = (
    "notifications.destinations.{id}.url must hold an http or https address, without a user name or password"
)
MSG_FAILED = "budget alerts to %s failed (%s) and will be retried"


class Delivery(Enum):
    SENT = "sent"
    REJECTED = "rejected"
    """The destination is up and refuses this alert: the others may still go through."""
    UNAVAILABLE = "unavailable"
    """The destination cannot take any alert now, or nobody knows whether it took this one."""


@dataclass(frozen=True)
class Alert:
    window_id: int
    budget_id: str
    period_start: str
    percent: int
    spent_micros: int
    limit_micros: int

    @property
    def id(self) -> str:
        return f"{self.window_id}-{self.percent}-{self.limit_micros}"


@dataclass(frozen=True)
class OpenDestination:
    id: str
    kind: str
    url: SecretStr


def open_destinations(settings: Notifications, environ: Mapping[str, str] | None = None) -> tuple[OpenDestination, ...]:
    """Read every address, or raise :class:`GatewayConfigError` naming the destination, never the address."""
    opened = tuple(OpenDestination(d.id, d.kind, resolve(d.url, environ)) for d in settings.destinations)
    for destination in opened:
        if not _is_http(destination.url.get_secret_value()):
            raise GatewayConfigError(MSG_BAD_ADDRESS.format(id=destination.id))
    return opened


def _is_http(address: str) -> bool:
    try:
        url = httpx.URL(address)
        url.raw_host.decode().encode("idna")  # as a lookup does: an empty or overlong label fails here
        return url.scheme in ("http", "https") and bool(url.host) and not url.userinfo
    except (httpx.InvalidURL, UnicodeError):
        return False


def send(transport: httpx.BaseTransport, destination: OpenDestination, alert: Alert) -> Delivery:
    body = _slack(alert) if destination.kind == "slack" else _webhook(alert)
    extensions = {"timeout": TIMEOUT.as_dict()}
    request = httpx.Request("POST", destination.url.get_secret_value(), json=body, extensions=extensions)
    try:
        response = _answer(transport, request)
    except (httpx.TransportError, TimeoutError) as exc:
        log.warning(MSG_FAILED, destination.id, type(exc).__name__)
        return Delivery.UNAVAILABLE
    response.close()
    if response.is_success:
        return Delivery.SENT
    log.warning(MSG_FAILED, destination.id, f"HTTP {response.status_code}")
    rejected = response.is_client_error and response.status_code != httpx.codes.TOO_MANY_REQUESTS
    return Delivery.REJECTED if rejected else Delivery.UNAVAILABLE


def _answer(transport: httpx.BaseTransport, request: httpx.Request) -> httpx.Response:
    """The response, or ``TimeoutError`` at the deadline. The request may go on until the caller closes the
    transport, on a daemon thread because one still looking up a name must not keep the process from ending."""
    answered: Future[httpx.Response] = Future()

    def request_it() -> None:
        try:
            answered.set_result(transport.handle_request(request))
        except Exception as exc:  # raised again in the round's own thread
            answered.set_exception(exc)

    threading.Thread(target=request_it, name="budget-alert", daemon=True).start()
    return answered.result(DEADLINE_SECONDS)


def _webhook(alert: Alert) -> dict[str, object]:
    return {
        "id": alert.id,
        "event": EVENT_THRESHOLD,
        "budget_id": alert.budget_id,
        "period_start": alert.period_start,
        "percent": alert.percent,
        "spent_usd": float(alert.spent_micros / MICROS_PER_DOLLAR),
        "limit_usd": float(alert.limit_micros / MICROS_PER_DOLLAR),
    }


def _slack(alert: Alert) -> dict[str, object]:
    text = MSG_SLACK.format(
        budget_id=alert.budget_id,
        percent=alert.percent,
        limit=alert.limit_micros / MICROS_PER_DOLLAR,
        period="" if alert.period_start == LIFETIME_START else MSG_PERIOD.format(period_start=alert.period_start),
        spent=alert.spent_micros / MICROS_PER_DOLLAR,
    )
    return {"text": html.escape(text, quote=False)}  # an unescaped <!channel> would notify everyone
