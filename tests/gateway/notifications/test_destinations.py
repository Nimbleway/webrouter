"""What is posted to each kind of destination, and how its address is read and kept out of sight."""

from __future__ import annotations

import threading
from collections.abc import Callable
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
from web_router_gateway.notifications import destinations, open_destinations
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
        "id": "7-80-200000000",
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


def _send_through(handler: Callable[[httpx.Request], httpx.Response]) -> Delivery:
    destination = OpenDestination("ops", "webhook", SecretStr(f"http://alerts.example.invalid/{SECRET}"))
    return send(httpx.MockTransport(handler), destination, Alert(7, BUDGET, "2026-12-01", 80, 80, 100))


def test_a_failure_is_logged_by_type_because_its_text_can_hold_the_address(caplog: pytest.LogCaptureFixture) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}")

    assert _send_through(fail) is Delivery.UNAVAILABLE
    assert "alerts to ops failed (ConnectError)" in caplog.text
    assert SECRET not in caplog.text


def test_a_request_stuck_past_its_deadline_is_left_on_a_daemon_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(destinations, "DEADLINE_SECONDS", 0.1)
    release, daemons = threading.Event(), []

    def look_up_a_name(_: httpx.Request) -> httpx.Response:
        daemons.append(threading.current_thread().daemon)
        release.wait(10)
        return httpx.Response(200)

    assert _send_through(look_up_a_name) is Delivery.UNAVAILABLE
    release.set()
    assert daemons == [True]


def test_a_request_to_a_silent_destination_ends_before_its_transport_closes(
    sink: Sink, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests: list[threading.Thread] = []

    class Noting(httpx.HTTPTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            requests.append(threading.current_thread())
            return super().handle_request(request)

    monkeypatch.setattr(destinations, "DEADLINE_SECONDS", 0.2)
    sink.answer.clear()
    with Noting() as transport:
        alert = Alert(7, BUDGET, "2026-12-01", 80, 80, 100)
        assert send(transport, OpenDestination("ops", "webhook", SecretStr(sink.url)), alert) is Delivery.UNAVAILABLE
        [request] = requests
        request.join(5)
        assert not request.is_alive()


def test_an_answer_is_closed_so_its_connection_is_free_again() -> None:
    response = httpx.Response(200, stream=httpx.ByteStream(b"ok"))
    assert _send_through(lambda _: response) is Delivery.SENT
    assert response.is_closed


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
