"""Fixed values of the paid-call pipeline."""

from __future__ import annotations

OPERATIONS = ("search", "extract", "answer")
"""The methods the pipeline serves."""

HOLD_SECONDS = 600
"""How long a hold lives before orphan recovery may charge it; a call that outlives it is charged its estimate."""

MIN_HOLD_MICROS = 1
"""Every call holds at least this much, so a free call still has the reservation its spend events hang from."""

KEY_LEDGER = "key:{kid}"
"""The soft window every call of a key is held in: it never refuses, and it gives each call a ledger row."""
LEDGER_LIMIT_MICROS = 0

TEAM_BUDGET = "team:{team}:{period}"
"""A team's hard budget window, one per configured period."""

UNPRICED_DENY = "deny"
UNPRICED_UNMETERED = "unmetered"
UNPRICED_FLAT = "flat:"

ANSWERED = "answered"
FAILED = "failed"
MS_PER_SECOND = 1000
