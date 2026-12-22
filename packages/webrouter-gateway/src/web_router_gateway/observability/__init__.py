"""Liveness, readiness and private metrics for the Gateway's listeners.

``/healthz`` answers while the process runs. ``/readyz`` answers from this replica's phase and its
dependency checks (:mod:`.readiness`). ``/metrics`` is Prometheus text behind a read-only scrape token
(:mod:`.scrape`), on the admin listener. :func:`observability` builds all three from the configuration and
the open store; the server wraps each listener's app with :func:`with_probes` and :func:`with_metrics`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.engine import URL

from web_router_gateway.config import GatewayConfig
from web_router_gateway.observability.asgi import MetricsEndpoint, with_metrics, with_probes
from web_router_gateway.observability.checks import sql_dependency
from web_router_gateway.observability.readiness import Dependency, Phase, Readiness
from web_router_gateway.observability.scrape import ScrapeAuth


@dataclass
class Observability:
    readiness: Readiness
    endpoint: MetricsEndpoint


def observability(
    config: GatewayConfig, engine: Engine, url: URL, *, environ: Mapping[str, str] | None = None
) -> Observability:
    """Probes and metrics for one process: the store's database, at ``url``, is the dependency ``/readyz`` checks."""
    readiness = Readiness([sql_dependency(engine, url)])
    scrape = ScrapeAuth(config.telemetry.scrape_tokens, environ=environ)
    return Observability(readiness, MetricsEndpoint(readiness, scrape, enabled=config.telemetry.prometheus))


__all__ = [
    "Dependency",
    "MetricsEndpoint",
    "Observability",
    "Phase",
    "Readiness",
    "ScrapeAuth",
    "observability",
    "sql_dependency",
    "with_metrics",
    "with_probes",
]
