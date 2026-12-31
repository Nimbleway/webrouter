"""What each call left behind, under the handle its shaped result carries: what ``fetch_raw`` and a job's poll read."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from web_router.constants import MCP_HANDLE_LIMIT, MCP_HANDLE_TEMPLATE, MCP_MSG_NOT_A_JOB
from web_router.mcp.shaping_cache import whole_of
from web_router.providers.base import BrowseJob, ResearchJob

if TYPE_CHECKING:
    from web_router.hooks import PolicyCall


@dataclass
class Record:
    """What one call left behind: its handle, and everything the shaped result dropped."""

    handle: str
    tool: str
    raw: Any = None
    job: ResearchJob | BrowseJob | None = None
    pages: Any = field(default=None, repr=False, compare=False)
    """``fetch_raw``'s masked JSON of ``raw``, kept while it is read in pages (:mod:`web_router.mcp.raw_tool`)."""
    text: str | None = None
    """A read page's full text, credentials masked, which ``fetch_raw`` pages in place of the raw payload; ``None``
    for other calls."""
    text_stamp: int | None = field(default=None, repr=False, compare=False)
    """:func:`~web_router.mcp.masking.configured_stamp` when ``text`` was masked."""
    text_unmoved: int | None = field(default=None, repr=False, compare=False)
    """How much of ``text``'s start a later masking left as it was; ``None`` while no offset given out is in doubt."""
    text_offsets: set[int] = field(default_factory=set, repr=False, compare=False)
    """The offsets past ``text_unmoved`` given out since that masking, which are right again."""
    unchecked: dict[tuple[str, str], PolicyCall] = field(default_factory=dict, repr=False, compare=False)
    """The call of each result with no policy decision yet, by its method and the result's JSON: ``fetch_raw`` checks
    them before it shows the payload."""

    def not_a_job(self, poller: str, job_tool: str) -> ValueError:
        """What ``poller`` raises for this handle when ``job_tool`` didn't start it."""
        return ValueError(
            MCP_MSG_NOT_A_JOB.format(handle=self.handle, tool=self.tool, poller=poller, job_tool=job_tool)
        )


class HandleStore:
    """The session's handles, oldest evicted first: bounded, since a session outlives any one call.

    Its ``tag``, empty until a stateless replica sets one, sets its handles apart from the next replica's."""

    def __init__(self, limit: int = MCP_HANDLE_LIMIT) -> None:
        self.limit = limit
        self.tag = ""
        self._records: OrderedDict[str, Record] = OrderedDict()
        self._issued = 0
        self.checking: list[str] = []
        """Handles whose result a policy hook is checking, once per check: ``fetch_raw`` refuses them until it ends."""

    def add(
        self, tool: str, *, raw: Any = None, job: ResearchJob | BrowseJob | None = None, text: str | None = None
    ) -> Record:
        """Store what a call left behind and return the record, handle included."""
        self._issued += 1
        handle = MCP_HANDLE_TEMPLATE.format(tool=tool, tag=self.tag, number=self._issued)
        record = Record(handle=handle, tool=tool, raw=raw, job=job, text=text)
        self._records[record.handle] = record
        while len(self._records) > self.limit:
            self._records.popitem(last=False)
        return record

    def keep(self, tool: str, response: Any) -> Record:
        """:meth:`add` for a finished response: what :func:`whole_of` says ``fetch_raw`` returns for it."""
        return self.add(tool, raw=whole_of(response))

    def get(self, handle: str) -> Record | None:
        """The record under ``handle``, or ``None`` once it has been evicted."""
        return self._records.get(handle)

    def drop(self, handle: str) -> None:
        """Forget ``handle``: its record is gone for every later call, as if evicted."""
        self._records.pop(handle, None)

    def __len__(self) -> int:
        return len(self._records)
