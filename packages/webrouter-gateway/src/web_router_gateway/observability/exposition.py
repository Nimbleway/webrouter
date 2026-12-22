"""``/metrics``: this replica's phase and dependency checks, in Prometheus' text format (version 0.0.4).

Every label value is a fixed word from the code: a phase, a dependency name or a failure reason. Each HELP
line says how the series combines across replicas.
"""

from __future__ import annotations

from web_router_gateway.observability.constants import PREFIX
from web_router_gateway.observability.readiness import Phase, Readiness

PER_REPLICA = "Aggregate: per replica; sum across replicas for a count."
SUM_RATE = "Aggregate: sum per-replica rates across replicas."


def render(readiness: Readiness) -> str:
    phases = {f'phase="{phase.value}"': int(readiness.phase is phase) for phase in Phase}
    up = {f'dependency="{state.name}"': int(state.up) for state in readiness.states}
    failed = {f'dependency="{name}",reason="{why.value}"': n for (name, why), n in readiness.failures.items()}
    return (
        _metric("phase", "gauge", f"1 for this replica's current phase. {PER_REPLICA}", phases)
        + _metric(
            "dependency_up", "gauge", f"1 when this replica's last check of a dependency passed. {PER_REPLICA}", up
        )
        + _metric("dependency_check_failures_total", "counter", f"Failed dependency checks. {SUM_RATE}", failed)
    )


def _metric(name: str, kind: str, help_text: str, samples: dict[str, int]) -> str:
    name = PREFIX + name
    lines = [f"# HELP {name} {help_text}", f"# TYPE {name} {kind}"]
    lines += [f"{name}{{{labels}}} {value}" for labels, value in sorted(samples.items())]
    return "\n".join(lines) + "\n"
