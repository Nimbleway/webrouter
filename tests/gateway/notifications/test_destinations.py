"""What is posted to each kind of destination, and how its address is read and kept out of sight."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from tests.gateway.notifications.helpers import BUDGET
from tests.gateway.notifications.sink import SECRET, Sink
from web_router_gateway.budgets.periods import period_start
from web_router_gateway.config import GatewayConfig
from web_router_gateway.config.schema_notifications import Notifications
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.notifications import open_destinations
from web_router_gateway.notifications.destinations import Alert, Delivery, OpenDestination, send


def _settings(**changes: object) -> dict[str, object]:
    return {"id": "ops", "kind": "slack", "url": "env:ALERTS_URL", **changes}


def _post(sink: Sink, kind: str, budget_id: str = BUDGET, start: str = "2026-12-01") -> dict[str, object]:
    alert = Alert(7, budget_id, start, 80, 161_200_000, 200_000_000)
    with httpx.HTTPTransport() as transport:
        assert send(transport, OpenDestination("ops", kind, SecretStr(sink.url)), alert) is Delivery.SENT
    (body,) = sink.received
    return body


def test_a_webhook_gets_the_alert_as_fields(sink: Sink) -> None:
    assert _post(sink, "webhook") == {
        "id": "7-80",
        "event": "budget.threshold_reached",
        "budget_id": BUDGET,
        "period_start": "2026-12-01",
        "percent": 80,
        "spent_usd": 161.2,
        "limit_usd": 200.0,
    }


def test_slack_gets_text_that_cannot_mention_a_channel(sink: Sink) -> None:
    assert _post(sink, "slack", "<!channel>") == {
        "text": "WebRouter Gateway: budget &lt;!channel&gt; reached 80% of $200.00 "
        "in the period that started 2026-12-01 ($161.20 spent)"
    }


def test_a_lifetime_alert_names_no_start_date(sink: Sink) -> None:
    assert _post(sink, "slack", "key:abc:lifetime", period_start("lifetime", datetime.now(UTC))) == {
        "text": "WebRouter Gateway: budget key:abc:lifetime reached 80% of $200.00 ($161.20 spent)"
    }


def test_an_opened_address_is_hidden_in_repr() -> None:
    settings = Notifications.model_validate({"destinations": [_settings()]})
    opened = open_destinations(settings, {"ALERTS_URL": f"https://hooks.example.com/{SECRET}"})
    assert opened[0].url.get_secret_value().endswith(SECRET)
    assert SECRET not in repr(opened)


@pytest.mark.parametrize(
    "address",
    [
        f"ftp://example.com/{SECRET}",
        f"https:///{SECRET}",
        f"https://example.com:{SECRET}/",
        f"https://user:{SECRET}@example.com/",
        f"https://a..example.com/{SECRET}",
        f"https://xn--/{SECRET}",
    ],
)
def test_an_unusable_address_is_refused_by_destination_id(address: str) -> None:
    settings = Notifications.model_validate({"destinations": [_settings()]})
    with pytest.raises(GatewayConfigError, match=r"notifications\.destinations\.ops\.url") as caught:
        open_destinations(settings, {"ALERTS_URL": address})
    assert SECRET not in str(caught.value)


@pytest.mark.parametrize(
    "notifications",
    [
        {"destinations": [_settings(), _settings(kind="webhook")]},
        {"destinations": [_settings(kind="email")]},
        {"percents": []},
        {"percents": [0]},
        {"percents": [101]},
        {"percents": [True]},
    ],
)
def test_bad_settings_are_refused(notifications: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate({"notifications": notifications})
