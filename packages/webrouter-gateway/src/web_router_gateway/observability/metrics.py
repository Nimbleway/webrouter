"""A small metrics registry: counters and gauges, exported in Prometheus' text format.

How each kind combines across replicas is in ``gateway/README.md`` and every metric's HELP line.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from web_router_gateway.observability.constants import (
    MSG_BAD_LABEL,
    MSG_BAD_METRIC_NAME,
    MSG_DUPLICATE_METRIC,
    MSG_LABELS_MISMATCH,
    PREFIX,
)
from web_router_gateway.observability.redact import forbidden, scrub

_NAME = re.compile(r"[a-z][a-z0-9_]*")
LabelKey = tuple[str, ...]


class Kind(StrEnum):
    COUNTER = "counter"
    GAUGE = "gauge"


class Aggregation(StrEnum):
    """How one series combines across replicas; stated in the metric's HELP line."""

    SUM_RATE = "sum per-replica rates across replicas"
    PER_REPLICA = "per replica; sum across replicas for a count"


@dataclass
class Metric:
    name: str
    help: str
    labels: tuple[str, ...]
    kind: Kind
    aggregation: Aggregation
    values: dict[LabelKey, float] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def key(self, labels: dict[str, object]) -> LabelKey:
        if set(labels) != set(self.labels):
            raise ValueError(MSG_LABELS_MISMATCH.format(name=self.name, expected=self.labels, given=tuple(labels)))
        return tuple(scrub(labels[label]) for label in self.labels)

    def set(self, value: float, **labels: object) -> None:
        key = self.key(labels)
        with self._lock:
            self.values[key] = float(value)

    def snapshot(self) -> dict[LabelKey, float]:
        with self._lock:
            return dict(self.values)


class Registry:
    """The metrics one process exports. ``collect`` callbacks refresh gauges right before each render."""

    def __init__(self) -> None:
        self.metrics: dict[str, Metric] = {}
        self.collectors: list[Callable[[], None]] = []

    def counter(self, name: str, help: str, labels: tuple[str, ...] = ()) -> Metric:
        return self._add(Metric(name, help, labels, Kind.COUNTER, Aggregation.SUM_RATE))

    def gauge(self, name: str, help: str, labels: tuple[str, ...] = ()) -> Metric:
        return self._add(Metric(name, help, labels, Kind.GAUGE, Aggregation.PER_REPLICA))

    def on_collect(self, collector: Callable[[], None]) -> None:
        self.collectors.append(collector)

    def collect(self) -> list[Metric]:
        for collector in self.collectors:
            collector()
        return list(self.metrics.values())

    def _add(self, metric: Metric) -> Metric:
        if not metric.name.startswith(PREFIX) or not _NAME.fullmatch(metric.name):
            raise ValueError(MSG_BAD_METRIC_NAME.format(name=metric.name, prefix=PREFIX))
        for label in metric.labels:
            if forbidden(label) or not _NAME.fullmatch(label):
                raise ValueError(MSG_BAD_LABEL.format(name=metric.name, label=label))
        if metric.name in self.metrics:
            raise ValueError(MSG_DUPLICATE_METRIC.format(name=metric.name))
        self.metrics[metric.name] = metric
        return metric
