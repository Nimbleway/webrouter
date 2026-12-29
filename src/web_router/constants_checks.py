"""How long an isolated check may take, how many run at once, and what its errors say."""

from __future__ import annotations

CHECK_TIMEOUT_S = 2.0
"""The longest a call waits for one isolated check; less when the call's own deadline is nearer."""

CHECKS_AT_ONCE = 64
"""The isolated checks this process runs at once. One that hangs holds its place until it ends."""

CHECK_THREAD_NAME = "web-router-check"

CHECK_TIMED_OUT = "no answer within {seconds:.3g} seconds"
CHECK_OUTLASTED_CALL = "the isolated check on {attempt} had not answered"
CHECKS_FULL = "too many isolated checks are already running"
