"""A small metrics registry: counters, gauges and histograms, exported in Prometheus' text format.

Each metric says how its series combine across replicas, and its HELP line says it too:

- a **counter** counts this replica's own events, so a dashboard sums per-replica rates
  (``sum by (...) (rate(x[5m]))``);
- a **replicated gauge** reports state read from the shared database, the same logical series on every
  replica, so a dashboard takes the max for each series (``max by (...) (x)``) and never sums it;
- a **local gauge** reports this replica alone (ready, draining, a dependency as this replica sees it),
  so it is read per replica, or summed for a count of replicas.

Label names are checked when a metric is defined and label values scrubbed when recorded
(:mod:`~web_router_gateway.observability.redact`), so a key, credential or URL never becomes a series.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from web_router_gateway.observability.constants import (
    LATENCY_BUCKETS,
    MSG_BAD_BUCKETS,
    MSG_BAD_LABEL,
    MSG_BAD_METRIC_NAME,
    MSG_DUPLICATE_METRIC,
    MSG_LABELS_MISMATCH,
    MSG_NEGATIVE_INCREMENT,
    MSG_REPEATED_LABEL,
    PREFIX,
)
from web_router_gateway.observability.redact import forbidden, scrub

_NAME = re.compile(r"[a-z][a-z0-9_]*")
LabelKey = tuple[str, ...]


class Kind(StrEnum):
    COUNTER = "counter"
    GAUGE = "gauge"
    HISTOGRAM = "histogram"


class Aggregation(StrEnum):
    """How one series combines across replicas; stated in the metric's HELP line."""

    SUM_RATE = "sum per-replica rates across replicas"
    MAX = "max by logical series across replicas"
    PER_REPLICA = "per replica; sum across replicas for a count"


@dataclass
class Metric:
    name: str
    help: str
    labels: tuple[str, ...]
    kind: Kind
    aggregation: Aggregation
    buckets: tuple[float, ...] = ()
    values: dict[LabelKey, float] = field(default_factory=dict)
    counts: dict[LabelKey, list[int]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def key(self, labels: dict[str, object]) -> LabelKey:
        if set(labels) != set(self.labels):
            raise ValueError(MSG_LABELS_MISMATCH.format(name=self.name, expected=self.labels, given=tuple(labels)))
        return tuple(scrub(labels[label]) for label in self.labels)

    def inc(self, amount: float = 1.0, **labels: object) -> None:
        if self.kind is Kind.COUNTER and amount < 0:
            raise ValueError(MSG_NEGATIVE_INCREMENT)
        key = self.key(labels)
        with self._lock:
            self.values[key] = self.values.get(key, 0.0) + amount

    def set(self, value: float, **labels: object) -> None:
        key = self.key(labels)
        with self._lock:
            self.values[key] = float(value)

    def observe(self, value: float, **labels: object) -> None:
        key = self.key(labels)
        with self._lock:
            counts = self.counts.setdefault(key, [0] * (len(self.buckets) + 1))
            for index, bound in enumerate(self.buckets):
                if value <= bound:
                    counts[index] += 1
            counts[-1] += 1  # +Inf, which is also the count
            self.values[key] = self.values.get(key, 0.0) + value

    def snapshot(self) -> tuple[dict[LabelKey, float], dict[LabelKey, list[int]]]:
        with self._lock:
            return dict(self.values), {key: list(counts) for key, counts in self.counts.items()}


class Registry:
    """The metrics one process exports. ``collect`` callbacks refresh gauges right before each render."""

    def __init__(self) -> None:
        self.metrics: dict[str, Metric] = {}
        self.collectors: list[Callable[[], None]] = []

    def counter(self, name: str, help: str, labels: tuple[str, ...] = ()) -> Metric:
        return self._add(Metric(name, help, labels, Kind.COUNTER, Aggregation.SUM_RATE))

    def gauge(self, name: str, help: str, labels: tuple[str, ...] = (), *, replicated: bool = False) -> Metric:
        aggregation = Aggregation.MAX if replicated else Aggregation.PER_REPLICA
        return self._add(Metric(name, help, labels, Kind.GAUGE, aggregation))

    def histogram(
        self, name: str, help: str, labels: tuple[str, ...] = (), buckets: tuple[float, ...] = LATENCY_BUCKETS
    ) -> Metric:
        return self._add(Metric(name, help, labels, Kind.HISTOGRAM, Aggregation.SUM_RATE, buckets=tuple(buckets)))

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
        if len(set(metric.labels)) != len(metric.labels):
            raise ValueError(MSG_REPEATED_LABEL.format(name=metric.name, labels=metric.labels))
        if list(metric.buckets) != sorted(set(metric.buckets)):
            raise ValueError(MSG_BAD_BUCKETS.format(name=metric.name, buckets=metric.buckets))
        if metric.name in self.metrics:
            raise ValueError(MSG_DUPLICATE_METRIC.format(name=metric.name))
        self.metrics[metric.name] = metric
        return metric
