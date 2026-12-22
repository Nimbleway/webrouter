"""The metrics every Gateway process exports: its phase and its dependencies, refreshed on every scrape."""

from __future__ import annotations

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
        registry.on_collect(self._collect)

    def _collect(self) -> None:
        for phase in Phase:
            self.phase.set(1 if self.readiness.phase is phase else 0, phase=phase.value)
        for state in self.readiness.states:
            self.dependency_up.set(1 if state.up else 0, dependency=state.name)
        for (name, reason), count in self.readiness.failures.items():
            self.dependency_failures.set(count, dependency=name, reason=reason.value)
