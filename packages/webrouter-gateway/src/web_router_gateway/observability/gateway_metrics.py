"""The metrics every Gateway process exports: its phase, its dependencies, and its calls.

The probes' state is refreshed on every scrape. The call series are recorded by whoever serves a call,
through :meth:`GatewayMetrics.record_call` and :meth:`GatewayMetrics.track_hold`; their labels are a
method, a provider and an outcome code, never a key, a team's secret or a URL.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from web_router_gateway.observability.constants import PREFIX
from web_router_gateway.observability.metrics import Registry
from web_router_gateway.observability.readiness import Phase, Readiness


class GatewayMetrics:
    def __init__(self, registry: Registry, readiness: Readiness) -> None:
        self.registry = registry
        self.readiness = readiness
        self.phase = registry.gauge(f"{PREFIX}phase", "1 for this replica's current phase.", ("phase",))
        self.dependency_up = registry.gauge(
            f"{PREFIX}dependency_up", "1 when this replica's last check of a dependency passed.", ("dependency",)
        )
        self.dependency_failures = registry.counter(
            f"{PREFIX}dependency_check_failures_total", "Failed dependency checks.", ("dependency", "reason")
        )
        self.calls = registry.counter(
            f"{PREFIX}calls_total", "Calls served, by method, provider and outcome.", ("method", "provider", "outcome")
        )
        self.latency = registry.histogram(
            f"{PREFIX}call_duration_seconds", "Time from admission to answer.", ("method", "outcome")
        )
        self.holds = registry.gauge(f"{PREFIX}holds_in_flight", "Budget holds this replica has open.")
        self.holds.set(0)
        registry.on_collect(self._collect)

    def record_call(self, *, method: str, provider: str, outcome: str, seconds: float) -> None:
        self.calls.inc(method=method, provider=provider, outcome=outcome)
        self.latency.observe(seconds, method=method, outcome=outcome)

    @contextmanager
    def track_hold(self) -> Iterator[None]:
        """Count a hold as open for the duration of the block: the saturation signal."""
        self.holds.inc()
        try:
            yield
        finally:
            self.holds.inc(-1)

    def _collect(self) -> None:
        for phase in Phase:
            self.phase.set(1 if self.readiness.phase is phase else 0, phase=phase.value)
        for state in self.readiness.states:
            self.dependency_up.set(1 if state.up else 0, dependency=state.name)
        for (name, reason), count in self.readiness.failures.items():
            self.dependency_failures.set(count, dependency=name, reason=reason.value)
