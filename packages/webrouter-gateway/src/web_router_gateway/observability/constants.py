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
SCRAPE_REALM = 'Bearer realm="webrouter-gateway-metrics"'

UNAUTHORIZED_CODE = "unauthorized"
MSG_UNAUTHORIZED = "send this Gateway's metrics scrape token as Authorization: Bearer <token>"
NOT_READY_CODE = "not_ready"
MSG_TOKEN_READING = "the metrics scrape token is still being read; retry shortly"
TOKEN_READ_TIMEOUT_SECONDS = 1.0  # a scrape waits this long on a token read already in flight
NOT_FOUND_CODE = "not_found"
MSG_METRICS_OFF = "metrics are not served: telemetry.prometheus is off or no scrape token is configured"

# Every metric the Gateway exports starts with this.
PREFIX = "webrouter_gateway_"
