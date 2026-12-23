"""The exact text ``/metrics`` serves."""

# ruff: noqa: E501 -- the pinned lines are Prometheus text, one sample or HELP line each

from __future__ import annotations

from tests.gateway.observability.conftest import Switch
from web_router_gateway.observability import Readiness
from web_router_gateway.observability.exposition import render

TEXT = """\
# HELP webrouter_gateway_phase 1 for this replica's current phase. Aggregate: per replica; sum across replicas for a count.
# TYPE webrouter_gateway_phase gauge
webrouter_gateway_phase{phase="draining"} 0
webrouter_gateway_phase{phase="ready"} 1
webrouter_gateway_phase{phase="starting"} 0
# HELP webrouter_gateway_dependency_up 1 when this replica's last check of a dependency passed. Aggregate: per replica; sum across replicas for a count.
# TYPE webrouter_gateway_dependency_up gauge
webrouter_gateway_dependency_up{dependency="database"} 0
# HELP webrouter_gateway_dependency_check_failures_total Failed dependency checks. Aggregate: sum per-replica rates across replicas.
# TYPE webrouter_gateway_dependency_check_failures_total counter
webrouter_gateway_dependency_check_failures_total{dependency="database",reason="error"} 1
"""


async def test_a_ready_replica_with_one_failed_check_renders_the_three_metrics() -> None:
    readiness = Readiness([Switch(up=False).dependency()])
    readiness.mark_ready()
    await readiness.status()
    assert render(readiness) == TEXT
