"""Metric definitions, label redaction and the text format, with each metric's cross-replica aggregation."""

from __future__ import annotations

import pytest

from web_router_gateway.auth import Plane, generate
from web_router_gateway.observability import GatewayMetrics, Readiness, Registry
from web_router_gateway.observability.exposition import render
from web_router_gateway.observability.redact import scrub


@pytest.mark.parametrize(
    "value",
    [
        generate(Plane.DATA).token,
        generate(Plane.ADMIN).token,
        "https://example.com/page?token=abc",
        "postgresql://user:pw@db/gateway",
        "user@example.com",
        "sk" + "-proj-abcdefghijkl",  # split so the repository's key scan does not flag a fake key
        "tvly" + "-dev-0a1b2c3d4e5f6a7b8c9d",
        "0f9e8d7c6b5a49382716",
        "AKIA" + "ABCDEFGHIJKLMNOP",
        "wrk_abcdefghijklmnop",
    ],
)
def test_secrets_and_urls_become_redacted(value: str) -> None:
    assert scrub(value) == "redacted"


@pytest.mark.parametrize("value", ["search", "tavily", "budget_store_unavailable", "brightdata", "ok", "429"])
def test_ordinary_labels_pass(value: str) -> None:
    assert scrub(value) == value


def test_long_labels_are_cut() -> None:
    assert scrub("a-" * 100) == ("a-" * 32)


@pytest.mark.parametrize(
    "label", ["key", "kid", "url", "query", "prompt", "Domain", "api_key", "auth_header", "password"]
)
def test_labels_that_carry_secrets_cannot_be_defined(label: str) -> None:
    with pytest.raises(ValueError, match="could carry"):
        Registry().counter("webrouter_gateway_x_total", "x", (label,))


@pytest.mark.parametrize("name", ["calls_total", "webrouter_gateway_Calls", "webrouter_gateway_a-b"])
def test_metric_names_are_prefixed_and_plain(name: str) -> None:
    with pytest.raises(ValueError, match="must start with"):
        Registry().gauge(name, "x")


def test_definitions_are_unique_and_labels_exact() -> None:
    registry = Registry()
    counter = registry.counter("webrouter_gateway_x_total", "x", ("method",))
    with pytest.raises(ValueError, match="already defined"):
        registry.gauge("webrouter_gateway_x_total", "x")
    with pytest.raises(ValueError, match="takes labels"):
        counter.inc(provider="tavily")
    with pytest.raises(ValueError, match="only goes up"):
        counter.inc(-1, method="search")


def test_text_format_names_each_aggregation() -> None:
    registry = Registry()
    registry.counter("webrouter_gateway_c_total", "Calls.", ("method",)).inc(2, method="search")
    registry.gauge("webrouter_gateway_budget_remaining", "Left.", ("team",), replicated=True).set(1.5, team="ops")
    registry.gauge("webrouter_gateway_ready", "Ready.").set(1)
    text = render(registry)
    assert "# HELP webrouter_gateway_c_total Calls. Aggregate: sum per-replica rates across replicas." in text
    assert "# TYPE webrouter_gateway_c_total counter" in text
    assert 'webrouter_gateway_c_total{method="search"} 2' in text
    assert "Aggregate: max by logical series across replicas." in text
    assert 'webrouter_gateway_budget_remaining{team="ops"} 1.5' in text
    assert "webrouter_gateway_ready 1\n" in text
    assert "Aggregate: per replica; sum across replicas for a count." in text


def test_histograms_are_cumulative() -> None:
    registry = Registry()
    latency = registry.histogram("webrouter_gateway_d_seconds", "D.", ("method",), buckets=(0.1, 1.0))
    for seconds in (0.1, 0.5, 5.0):  # a value on a bound counts in that bucket
        latency.observe(seconds, method="search")
    text = render(registry)
    assert 'webrouter_gateway_d_seconds_bucket{method="search",le="0.1"} 1' in text
    assert 'webrouter_gateway_d_seconds_bucket{method="search",le="1"} 2' in text
    assert 'webrouter_gateway_d_seconds_bucket{method="search",le="+Inf"} 3' in text
    assert 'webrouter_gateway_d_seconds_count{method="search"} 3' in text
    assert 'webrouter_gateway_d_seconds_sum{method="search"} 5.6' in text


def test_label_values_are_escaped() -> None:
    registry = Registry()
    registry.counter("webrouter_gateway_e_total", "E.", ("outcome",)).inc(outcome='a"b\\c\nd')
    assert 'outcome="a\\"b\\\\c\\nd"' in render(registry)


def test_gateway_metrics_record_calls_holds_and_phase() -> None:
    readiness = Readiness()
    registry = Registry()
    metrics = GatewayMetrics(registry, readiness)
    metrics.record_call(method="search", provider="tavily", outcome="ok", seconds=0.2)
    metrics.record_call(method="search", provider=generate(Plane.DATA).token, outcome="ok", seconds=0.2)
    with metrics.track_hold():
        assert "webrouter_gateway_holds_in_flight 1\n" in render(registry)
    text = render(registry)
    assert "webrouter_gateway_holds_in_flight 0\n" in text
    assert 'webrouter_gateway_calls_total{method="search",provider="tavily",outcome="ok"} 1' in text
    assert 'provider="redacted"' in text
    assert 'webrouter_gateway_phase{phase="starting"} 1' in text
    readiness.drain()
    assert 'webrouter_gateway_phase{phase="draining"} 1' in render(registry)


@pytest.mark.parametrize("buckets", [(1.0, 0.1), (0.1, 0.1)])
def test_histogram_buckets_ascend_without_repeats(buckets: tuple[float, ...]) -> None:
    with pytest.raises(ValueError, match="ascending"):
        Registry().histogram("webrouter_gateway_e_seconds", "E.", buckets=buckets)


def test_a_label_is_named_once() -> None:
    with pytest.raises(ValueError, match="twice"):
        Registry().counter("webrouter_gateway_f_total", "F.", ("method", "method"))
