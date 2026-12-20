"""Prometheus' text exposition format (version 0.0.4) for a :class:`Registry`."""

from __future__ import annotations

import math

from web_router_gateway.observability.metrics import Kind, LabelKey, Metric, Registry


def render(registry: Registry) -> str:
    lines: list[str] = []
    for metric in registry.collect():
        help_text = f"{metric.help} Aggregate: {metric.aggregation.value}."
        lines.append(f"# HELP {metric.name} {_escape_help(help_text)}")
        lines.append(f"# TYPE {metric.name} {metric.kind.value}")
        lines.extend(_samples(metric))
    return "\n".join(lines) + "\n"


def _samples(metric: Metric) -> list[str]:
    values, counts = metric.snapshot()
    if metric.kind is not Kind.HISTOGRAM:
        return [f"{metric.name}{_labels(metric.labels, key)} {_number(value)}" for key, value in sorted(values.items())]
    lines: list[str] = []
    for key, bucket_counts in sorted(counts.items()):
        bounds = [*(_number(bound) for bound in metric.buckets), "+Inf"]
        for bound, count in zip(bounds, bucket_counts, strict=True):
            lines.append(f"{metric.name}_bucket{_labels((*metric.labels, 'le'), (*key, bound))} {count}")
        lines.append(f"{metric.name}_sum{_labels(metric.labels, key)} {_number(values.get(key, 0.0))}")
        lines.append(f"{metric.name}_count{_labels(metric.labels, key)} {bucket_counts[-1]}")
    return lines


def _labels(names: tuple[str, ...], values: LabelKey) -> str:
    if not names:
        return ""
    pairs = ",".join(f'{name}="{_escape_value(value)}"' for name, value in zip(names, values, strict=True))
    return "{" + pairs + "}"


def _number(value: float) -> str:
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    if math.isnan(value):
        return "NaN"
    return repr(int(value)) if value == int(value) else repr(value)


def _escape_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _escape_help(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n")
