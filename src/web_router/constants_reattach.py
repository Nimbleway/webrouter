"""What reattaching to a research run or browse task started earlier can rely on, and what it says when it cannot.

A job's start is what bills. A caller that kept a job id -- a process that restarted, a queue worker that took over
-- reattaches to the run instead of starting it again, through ``reattach_research`` and ``reattach_browse``.
"""

from __future__ import annotations

from typing import Literal

JobReattach = Literal["lookup", "idempotent_submit"]
"""One way a backend lets a caller come back to a run started earlier.

``lookup``: the run is polled and cancelled by its job id alone, which is what ``reattach_research`` and
``reattach_browse`` need. ``idempotent_submit``: starting the same request again hands back the same run instead of
billing a second one.
"""

REATTACH_LOOKUP: JobReattach = "lookup"

MSG_REATTACH_UNSUPPORTED = (
    "Provider {provider!r} cannot reattach to run {job_id!r}: {reason} Nothing was started or billed."
)

MSG_REATTACH_NOT_TRACKED = "it answers inside the request that starts the run, so there is no run to come back to."

MSG_REATTACH_HELD = (
    "its job ids are known only to the router that started them. An 'auto' job id is the chain entry that ran the "
    "job, a ':', then that backend's own id: reattach on that entry with that id."
)

MSG_REATTACH_BLANK_ID = "a blank id names no run to reattach to."
