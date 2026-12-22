"""Alerts leave through the proxy the environment names, and neither its password nor the address is logged."""

from __future__ import annotations

import base64
import logging

import pytest

from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.notifications.helpers import BUDGET, LIMIT, PERCENTS, spend, wait_for, webhook
from tests.gateway.notifications.sink import SECRET, Sink
from web_router_gateway.notifications import alert_worker

PASSWORD = "s3cret-proxy"
BASIC = base64.b64encode(f"user:{PASSWORD}".encode()).decode()
DEAD = "http://127.0.0.1:1"


@pytest.fixture(autouse=True)
def no_proxy_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)


def _alert(store: Store, address: str, sink: Sink) -> None:
    spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), 5_000_000)
    with alert_worker(store.engine, PERCENTS, (webhook(address),)):
        wait_for(lambda: sink.targets)


@pytest.mark.parametrize(
    ("variable", "scheme", "address", "target"),
    [
        ("HTTP_PROXY", "http://", f"http://alerts.example.invalid:8080/{SECRET}", None),
        ("HTTPS_PROXY", "http://", f"https://alerts.example.invalid/{SECRET}", "alerts.example.invalid:443"),
        ("ALL_PROXY", "", f"https://alerts.example.invalid/{SECRET}", "alerts.example.invalid:443"),
    ],
)
def test_an_alert_goes_through_the_proxy(
    store: Store,
    sink: Sink,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    variable: str,
    scheme: str,
    address: str,
    target: str | None,
) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv(variable, f"{scheme}user:{PASSWORD}@127.0.0.1:{sink.port}")
    monkeypatch.setenv("NO_PROXY", "other.example.invalid")
    _alert(store, address, sink)
    assert sink.targets == [target or address]
    assert "connect_tcp" in caplog.text  # the HTTP library's own debug log is on
    assert not [secret for secret in (SECRET, PASSWORD, BASIC) if secret in caplog.text]


@pytest.mark.parametrize(
    ("host", "bypass"),
    [("127.0.0.1", "127.0.0.1"), ("127.0.0.1", "127.0.0.1:{port}"), ("localhost", ".localhost")],
)
def test_a_bypassed_destination_is_called_directly(
    store: Store, sink: Sink, monkeypatch: pytest.MonkeyPatch, host: str, bypass: str
) -> None:
    monkeypatch.setenv("HTTP_PROXY", DEAD)
    monkeypatch.setenv("NO_PROXY", bypass.format(port=sink.port))
    _alert(store, sink.url.replace("127.0.0.1", host), sink)
    assert sink.targets == [f"/{SECRET}"]


def test_a_bypassed_ipv6_destination_skips_the_proxy(
    store: Store, sink: Sink, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{sink.port}")
    monkeypatch.setenv("NO_PROXY", "::1")
    spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), 5_000_000)
    with alert_worker(store.engine, PERCENTS, (webhook("http://[::1]:1/"),)):  # nothing listens on port 1
        wait_for(lambda: "alerts to ops failed" in caplog.text)
    assert sink.targets == []
