"""Paths, status words, metric names and messages of the Gateway's probes and private metrics."""

from __future__ import annotations

HEALTH_PATH = "/healthz"
READY_PATH = "/readyz"
METRICS_PATH = "/metrics"

# The probes say no more than one of these words.
STATUS_OK = "ok"
STATUS_READY = "ready"
STATUS_DEGRADED = "degraded"
STATUS_STARTING = "starting"
STATUS_DRAINING = "draining"
STATUS_UNAVAILABLE = "unavailable"

# A dependency check that has not answered by then counts as down. Kept under the 1 s probe timeout
# orchestrators default to, so a hung database answers "degraded" instead of timing every probe out.
CHECK_TIMEOUT_SECONDS = 0.5
# Probes and scrapes arriving within this window reuse the last result instead of querying again.
CHECK_CACHE_SECONDS = 1.0

METRICS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
JSON_CONTENT_TYPE = "application/json"
REQUEST_ID_HEADER = "x-webrouter-request-id"
SCRAPE_REALM = 'Bearer realm="webrouter-gateway-metrics"'

UNAUTHORIZED_CODE = "unauthorized"
MSG_UNAUTHORIZED = "send this Gateway's metrics scrape token as Authorization: Bearer <token>"
NOT_FOUND_CODE = "not_found"
MSG_NOT_FOUND = "no such route"
MSG_METRICS_OFF = "metrics are not served: telemetry.prometheus is off or no scrape token is configured"

# Every metric the Gateway exports starts with this.
PREFIX = "webrouter_gateway_"
REDACTED = "redacted"
# A label value longer than this is cut: a label is a name, never a payload.
LABEL_MAX_CHARS = 64
# Label names that would carry a key id, a secret, a prompt or a URL; refused when a metric is defined.
FORBIDDEN_LABELS = frozenset(
    {"key", "kid", "key_id", "token", "secret", "credential", "url", "uri", "query", "prompt", "body", "domain", "ip"}
)
# A label name holding any of these (api_key, auth_header, password) is refused too.
FORBIDDEN_LABEL_PARTS = ("key", "token", "secret", "pass", "auth", "credential", "url", "uri", "email")
# Buckets, in seconds, for call latency: a cached search up to a slow research poll.
LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0)

MSG_BAD_METRIC_NAME = "metric name {name!r} must start with {prefix!r} and use only [a-z0-9_]"
MSG_BAD_LABEL = "metric {name}: label {label!r} could carry a secret, a key id or a URL; use a coarser label"
MSG_DUPLICATE_METRIC = "metric {name} is already defined"
MSG_REPEATED_LABEL = "metric {name} names a label twice: {labels}"
MSG_BAD_BUCKETS = "metric {name}: buckets must be distinct and ascending, not {buckets}"
MSG_LABELS_MISMATCH = "metric {name} takes labels {expected}, not {given}"
MSG_NEGATIVE_INCREMENT = "a counter only goes up"
MSG_DUPLICATE_DEPENDENCY = "dependency names must be unique: {names}"
