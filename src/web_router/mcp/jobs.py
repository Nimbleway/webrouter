"""What a status tool waits on: a research run or a browse task, for as long as the tool that started it waits.

``research`` and ``browse`` wait for their job before handing back a handle, and ``research_status`` and
``browse_status`` wait the same way, so the model never has to pace its polls: a call answers the moment the job
stops, and otherwise says it is still going once its wait runs out.
"""

from __future__ import annotations

import logging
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
from web_router.constants_policy import LOG_POLICY_ANSWER_UNCHECKED, MCP_MSG_ANSWER_UNCHECKED
from web_router.exceptions import BrowseTimeoutError, ProviderError, ResearchTimeoutError
from web_router.exceptions_policy import PolicyError
from web_router.mcp.shaping import shape_progress, vendor_fields
from web_router.providers.base import BrowseJob, ResearchJob
from web_router.types import BrowseResponse, ResearchProgress, ResearchResponse
from web_router.types_browse import BrowseProgress

if TYPE_CHECKING:
    from web_router.mcp.budget import ConnectionBudget
    from web_router.mcp.handles import HandleStore

_LOG = logging.getLogger(__name__)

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
        await job.aresult(timeout=wait)
    except (ResearchTimeoutError, BrowseTimeoutError):
        pass
    except ProviderError:
        if not job.progress.is_terminal:
            raise
    return job.progress


@overload
async def answered(job: ResearchJob, wait: float) -> ResearchResponse | None: ...
@overload
async def answered(job: BrowseJob, wait: float) -> BrowseResponse | None: ...


async def answered(job: ResearchJob | BrowseJob, wait: float) -> ResearchResponse | BrowseResponse | None:
    """A new ``job``'s answer, or ``None`` when it is to be handed back as a handle.

    That is one still going after ``wait`` seconds, and one that finished with an answer the router's own policy
    hooks could not decide on: it is billed, so an error in place of its handle would have the model pay for another.
    """
    try:
        return await job.aresult(timeout=wait)
    except (ResearchTimeoutError, BrowseTimeoutError):
        return None
    except PolicyError:
        raise
    except Exception as error:
        if job.progress.state != "completed":
            raise
        _LOG.warning(LOG_POLICY_ANSWER_UNCHECKED, type(error).__name__)  # not its text: it may quote the answer
        return None


def shape_unanswered(store: HandleStore, tool: str, job: ResearchJob | BrowseJob, wait: float) -> dict[str, Any]:
    """The handle to a ``job`` of ``tool``'s that has no answer to show, and a note that says why it has none."""
    note = MCP_MSG_ANSWER_UNCHECKED if job.progress.is_terminal else PENDING[tool]
    handle = store.add(tool, job=job).handle
    return {
        "handle": handle,
        "job_id": job.job_id,
        **vendor_fields(job.provider),
        "state": job.state,
        "truncated": False,
        "note": note.format(tool=tool, wait=wait, handle=handle),
    }


def shape_waited(
    progress: ResearchProgress | BrowseProgress, handle: str, wait: float, tool: str, budget: ConnectionBudget
) -> dict[str, Any]:
    """Report progress and tell the caller whether it can keep polling a running job."""
    shaped = shape_progress(progress, handle)
    if progress.state == "completed":  # with no answer: the router's hooks have not passed it
        shaped["note"] = MCP_MSG_ANSWER_UNCHECKED.format(tool=tool.removesuffix("_status"), handle=handle)
    elif not progress.is_terminal:
        note = MCP_STATUS_TIME_UP if budget.time_up() else MCP_STATUS_STILL_RUNNING
        shaped["note"] = note.format(wait=wait, tool=tool, handle=handle)
    return shaped
