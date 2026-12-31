"""What a status tool waits on: a research run or a browse task, for as long as the tool that started it waits.

``research`` and ``browse`` wait for their job before handing back a handle, and ``research_status`` and
``browse_status`` wait the same way, so the model never has to pace its polls: a call answers the moment the job
stops, and otherwise says it is still going once its wait runs out.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, overload

from web_router.constants import (
    MCP_MSG_BROWSE_PENDING,
    MCP_MSG_RESEARCH_PENDING,
    MCP_TOOL_BROWSE,
    MCP_TOOL_BROWSE_STATUS,
    MCP_TOOL_RESEARCH,
    MCP_TOOL_RESEARCH_STATUS,
    MCP_TOOL_WAITS,
)
from web_router.constants_mcp_context import MCP_STATUS_STILL_RUNNING, MCP_STATUS_TIME_UP
from web_router.constants_policy import MCP_MSG_ANSWER_UNCHECKED
from web_router.exceptions import ProviderError
from web_router.hooks_jobs import answered
from web_router.mcp.shaping import shape_pending, shape_progress
from web_router.providers.base import BrowseJob, ResearchJob
from web_router.types import ResearchProgress
from web_router.types_browse import BrowseProgress

if TYPE_CHECKING:
    from web_router.mcp.budget import ConnectionBudget
    from web_router.mcp.handles import HandleStore

PENDING: dict[str, str] = {MCP_TOOL_RESEARCH: MCP_MSG_RESEARCH_PENDING, MCP_TOOL_BROWSE: MCP_MSG_BROWSE_PENDING}
"""The methods that run as jobs, and the note a handle to one still going carries."""


def tool_waits(research_wait: float, browse_wait: float) -> dict[str, float]:
    """Seconds each tool that waits on a job waits: a status tool as long as the tool that started its job."""
    return {
        **MCP_TOOL_WAITS,
        MCP_TOOL_RESEARCH: research_wait,
        MCP_TOOL_RESEARCH_STATUS: research_wait,
        MCP_TOOL_BROWSE: browse_wait,
        MCP_TOOL_BROWSE_STATUS: browse_wait,
    }


@overload
async def settle(job: ResearchJob, wait: float) -> ResearchProgress: ...
@overload
async def settle(job: BrowseJob, wait: float) -> BrowseProgress: ...


async def settle(job: ResearchJob | BrowseJob, wait: float) -> ResearchProgress | BrowseProgress:
    """``job``'s progress after waiting up to ``wait`` seconds for it to stop.

    A job that failed or was cancelled has stopped too: :meth:`~web_router.providers.base.Job.aresult` raises for
    it, and its last progress, the reason included, is what the status tool reports. A poll that failed while the
    job is still going -- an auth error, an unrecognized status -- is raised as it is, as a single poll's was.
    """
    try:
        await answered(job, wait)
    except ProviderError:
        if not job.progress.is_terminal:
            raise
    return job.progress


def shape_unanswered(store: HandleStore, tool: str, job: ResearchJob | BrowseJob, wait: float) -> dict[str, Any]:
    """The handle to a ``job`` of ``tool``'s that has no answer to show, and a note that says why it has none."""
    note = MCP_MSG_ANSWER_UNCHECKED if job.awaits_check else PENDING[tool]
    handle = store.add(tool, job=job).handle
    return shape_pending(job, handle, wait=wait, note=note.replace("{tool}", tool))


def shape_waited(
    progress: ResearchProgress | BrowseProgress,
    handle: str,
    wait: float,
    tool: str,
    budget: ConnectionBudget,
    *,
    unchecked: bool = False,
) -> dict[str, Any]:
    """Report progress and tell the caller whether to keep polling: a job still running, or one ``unchecked``."""
    shaped = shape_progress(progress, handle)
    if unchecked:
        shaped["note"] = MCP_MSG_ANSWER_UNCHECKED.format(tool=tool.removesuffix("_status"), handle=handle)
    elif not progress.is_terminal:
        note = MCP_STATUS_TIME_UP if budget.time_up() else MCP_STATUS_STILL_RUNNING
        shaped["note"] = note.format(wait=wait, tool=tool, handle=handle)
    return shaped
