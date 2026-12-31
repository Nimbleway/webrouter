"""Fixed values of the paid-call pipeline."""

from __future__ import annotations

from collections.abc import Mapping

from web_router import InvalidParameterError
from web_router.exceptions import MissingParameterError, UnsupportedFormatError, UnsupportedParameterError
from web_router.exceptions_live_data import LiveDataSourceNotFoundError
from web_router.routing.candidates import REQUEST_OF
from web_router.types import NormalizedRequest
from web_router.types_live_data import LiveDataRequest

LIVE_DATA = "live_data"
REQUESTS: Mapping[str, type[NormalizedRequest]] = {
    "search": REQUEST_OF["search"],
    "extract": REQUEST_OF["extract"],
    "answer": REQUEST_OF["answer"],
    LIVE_DATA: LiveDataRequest,
}
"""Each method the pipeline serves, to the library's request model for it."""
OPERATIONS = tuple(REQUESTS)
"""The methods the pipeline serves."""

HOLD_SECONDS = 600
"""How long a hold lives unrenewed before orphan recovery may charge it at its estimate."""
HOLD_RENEW_SECONDS = HOLD_SECONDS / 3
"""How often a running call pushes its holds' expiry out, so one missed renewal still leaves them held."""

HINTS = frozenset({"effort", "search_depth"})
"""Options that say how hard to work or how much text to return: a call can run without one and still answer what was
asked. Every other option narrows the results, so none is ever left out."""

MIN_HOLD_MICROS = 1
"""Every call holds at least this much, so a free call still has the reservation its spend events hang from."""

KEY_LEDGER = "key:{kid}"
"""The soft window every call of a key is held in: it never refuses, and it gives each call a ledger row."""
LEDGER_LIMIT_MICROS = 0

TEAM_BUDGET = "team:{team}:{period}"
"""A team's hard budget window, one per configured period."""

FALLBACK_HOLD = "{request_id}:{n}"
"""The hold of a call's ``n``-th attempt after the first, which holds under the request id itself."""
DECISION_HOLD = "{request_id}:decision:{n}"
"""The hold of a priced router's ``n``-th decision in a call, apart from its attempts' holds."""

UNPRICED_DENY = "deny"
UNPRICED_FLAT = "flat:"

ANSWERED = "answered"
FAILED = "failed"
DECIDED = "decided"
"""A spend event's outcome for a network router's decision, held and settled apart from the vendor attempts."""
MS_PER_SECOND = 1000

UNSUPPORTED_ERRORS = (UnsupportedParameterError, UnsupportedFormatError, MissingParameterError)
"""The library's refusals of a parameter or format the backend does not take: the caller's request was wrong."""
UNSENT = frozenset(kind.__name__ for kind in (*UNSUPPORTED_ERRORS, InvalidParameterError, LiveDataSourceNotFoundError))
"""How an attempt refused before reaching its backend reports its error. A source the library refuses without any
request is one. A source found missing by a request is not: the library reports that attempt by the HTTP status
that request got, since it was sent and may be billed."""
PROVIDER_FIELD = "provider"
DECISION_BILLED = "its routing decision was billed and no vendor was sent; it is not run again"
"""The note on a request every backend refused unsent after a decider was charged: its answer says so, not retryable."""
LOG_DECISION_NOT_HELD = "routing decision not held: %s"
"""Logged with why a decision was not held: a reason below, or the code of the budget's refusal."""
NOT_HELD_CAP, NOT_HELD_SETTLED = "per_call_cap", "call_settled"
MSG_DECIDED_UNSENT = "its routing decision was billed, no attempt was sent"
MSG_AUTO_SPELLED = "auto takes no mode or other method here: send auto or {method}:auto, or name a backend"
