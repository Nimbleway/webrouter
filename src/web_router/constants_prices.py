"""The price list's fixed values: where it ships, how a unit divides, its messages, and how PRICING.md shows it.

Kept apart from :mod:`web_router.constants`, so that file stops growing.
"""

from __future__ import annotations

PRICES_DATA_DIR = "data"
PRICES_DATA_FILE = "prices.json"
"""Under the ``web_router`` package, so it ships in the wheel beside the code."""

UNPRICED_UNITS: frozenset[str] = frozenset({"token_billed", "unknown"})
"""Units with no fixed price, so no estimate before the call."""

PER_ONE: dict[str, float] = {
    "per_request": 1.0,
    "per_1k": 1000.0,
    "per_page": 1.0,
    "per_browser_minute": 1.0,
    "per_run": 1.0,
}
"""What ``price_usd`` is divided by to give the cost of one unit: one request, page, run or browser-minute."""

MSG_PRICE_SHAPE = "price row {key}: price_usd must be {expected} for unit {unit!r}"
MSG_PRICE_NEGATIVE = "price row {key}: price_usd must not be negative, got {price}"
MSG_PRICE_SOURCE = "price row {key}: a priced row needs source_url and checked"
MSG_PRICE_BROWSER_FIELD = (
    "price row {key}: {field} belongs on a per_browser_minute row, and must be a finite number, 0 or more"
)
MSG_PRICE_DUPLICATE = "price rows repeat (provider, method, mode): {keys}"
MSG_PRICE_LATENCY = (
    "price row {key}: latency needs p50 <= p90, n >= 1, runs and measured together, or none of them; "
    "run `make latency` rather than editing them"
)
MSG_PRICE_DEFAULTS = "price rows for {pair} name more than one default call: {modes}"

# How `make prices` writes a row into PRICING.md.
UNIT_TEXT: dict[str, str] = {
    "per_request": "per request",
    "per_1k": "per 1k",
    "per_page": "per page",
    "per_run": "per run",
}
"""A priced unit as PRICING.md's tables word it; ``per_browser_minute`` is shown as an hourly rate."""

MINUTES_PER_HOUR = 60

EMPTY = "—"
"""A table cell with nothing to say."""

MSG_PRICING_STALE = "PRICING.md's tables are stale: run `make prices`."
LATENCY_METHODS: frozenset[str] = frozenset({"search", "answer"})
"""The methods `make latency` measures; every other method's latency stays null, unknown."""
MSG_LATENCY_STALE = "prices.json's latency fields are stale: run `make latency`."

# A price snapshot (web_router.routing.price_snapshot): the prices one call is estimated and charged by.
LIST_VERSION_PREFIX = "list-"
"""The shipped price list's version starts with this, followed by its file's hash."""
MSG_SNAPSHOT_VERSION = "A price snapshot's version must be a non-empty string; got {value!r}."
MSG_OVERRIDE_KEY = "A price override's key must be a (method, backend, mode) tuple of strings; got {key!r}."
MSG_OVERRIDE_PRICE = "The price override for {key!r} must be a finite number of US dollars, 0 or more; got {value!r}."
MSG_OVERRIDE_TWICE = "{key!r} and {other!r} name one price, at {price!r} and {other_price!r}: keep one of them."
MSG_OVERRIDE_DELEGATING = (
    "{key!r} cannot take a price override: {backend!r} routes to other backends, and each one it starts is priced"
    " on its own. Override those backends' prices instead."
)
