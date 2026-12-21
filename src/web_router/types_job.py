"""Where a job is, and how a finished research run or answer ended.

Kept apart so ``types.py`` stops growing; ``types.py`` imports these back, so ``web_router.types.JobState`` and the
rest still resolve. This module imports nothing of the package's.
"""

from __future__ import annotations

from typing import Literal

JobState = Literal["queued", "running", "completed", "failed", "cancelled"]
"""Where a job -- work the backend carries on with after the call that started it -- currently is.

``queued`` and ``running`` are the two non-terminal states; a job in any of the other three will not change again. Every
method that is a job shares it, so what "finished" means cannot drift from one method to the next.
"""

ResearchState = JobState
"""Where a research run currently is: research is a job, so this is :data:`JobState`."""

ResearchOutcome = Literal["complete", "partial"]
"""Whether a finished run answered the whole question or stopped early.

``partial`` only when the backend itself said so -- an exhausted budget, a truncated generation. A run that simply
found little is ``complete``: it finished the work it was asked to do.
"""
