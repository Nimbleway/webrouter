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

MIN_HOLD_MICROS = 1
"""Every call holds at least this much, so a free call still has the reservation its spend events hang from."""

KEY_LEDGER = "key:{kid}"
"""The soft window every call of a key is held in: it never refuses, and it gives each call a ledger row."""
LEDGER_LIMIT_MICROS = 0

TEAM_BUDGET = "team:{team}:{period}"
"""A team's hard budget window, one per configured period."""

UNPRICED_DENY = "deny"
UNPRICED_FLAT = "flat:"

ANSWERED = "answered"
FAILED = "failed"
MS_PER_SECOND = 1000

UNSUPPORTED_ERRORS = (UnsupportedParameterError, UnsupportedFormatError, MissingParameterError)
"""The library's refusals of a parameter or format the backend does not take: the caller's request was wrong."""
UNSENT = frozenset(kind.__name__ for kind in (*UNSUPPORTED_ERRORS, InvalidParameterError, LiveDataSourceNotFoundError))
"""How an attempt refused before reaching its backend reports its error. A source the library's own lookup does
not find is one. A source the backend answers it lacks is not: the library reports that attempt by the backend's
HTTP status, since its run request was sent and may be billed."""
