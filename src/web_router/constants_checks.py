"""How long an ``admit`` hook or a check may take, how many run at once, and what a refusal of theirs says."""

from __future__ import annotations

CHECK_TIMEOUT_S = 2.0
"""The longest a call waits for one check; less when the call's own deadline is nearer."""

ENFORCING_CHECKS = 64
"""The checks this process runs at once for its calls. One that hangs holds its place until it ends."""

SHADOW_CHECKS = 16
"""The shadow checks this process runs at once, counted apart from :data:`ENFORCING_CHECKS`."""

CHECK_THREAD_NAME = "web-router-check"

CHECK_TIMED_OUT = "no answer within {seconds:.3g} seconds"
CHECK_POOL_FULL = "too many checks are already running"
CHECK_NOT_SETTLED = "it still rewrites the request the other checks settled on"
CHECK_REWROTE_KIND = "its rewrite changed the request's method or vendor mode"
