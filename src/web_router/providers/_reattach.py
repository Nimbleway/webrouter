"""Picking a research run or browse task started earlier back up by its job id, without starting it again."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, cast

from web_router.constants_reattach import (
    MSG_REATTACH_BLANK_ID,
    MSG_REATTACH_HELD,
    MSG_REATTACH_NOT_TRACKED,
    REATTACH_LOOKUP,
    JobReattach,
)
from web_router.exceptions_reattach import ReattachUnsupportedError
from web_router.exceptions_typed import InvalidParameterError

if TYPE_CHECKING:
    from web_router.providers.base import BrowseJob, BrowseProvider, ResearchJob, ResearchProvider
    from web_router.types import BrowseRequest, ResearchRequest


class _Reattachable:
    """What every research and browse backend says about reattaching, and the checks a reattach runs first."""

    reattach_support: ClassVar[frozenset[JobReattach] | None] = None
    """How a run started earlier, by this process or another, can be picked back up: see :data:`JobReattach`.

    Empty when neither way works. ``None``, the default, reads ``resumable``: ``{"lookup"}`` for a backend that
    polls runs by id, empty for one that answers inside the request. :meth:`reattachment` gives the value in force.
    """

    if TYPE_CHECKING:
        name: ClassVar[str]
        resumable: ClassVar[bool]

        def validate(self, request: Any) -> None: ...
        def poll(self, request: Any, job_id: str) -> Any: ...
        async def apoll(self, request: Any, job_id: str) -> Any: ...

    @classmethod
    def reattachment(cls) -> frozenset[JobReattach]:
        """The ways this backend lets a caller come back to a run, :attr:`reattach_support` or what it defaults to."""
        if cls.reattach_support is not None:
            return cls.reattach_support
        return frozenset({REATTACH_LOOKUP}) if cls.resumable else frozenset()

    def _adopt(self, request: Any, job_id: str) -> None:
        """Take back what this instance would have kept had it started the run, such as a session a cancel ends too.

        Called once the first poll found the run, with the request it was started with. Nothing by default.
        """

    def _check_reattach(self, request: Any, job_id: str) -> None:
        """Raise before any request when ``job_id`` is blank, this backend cannot look a run up by id, or ``request``
        asks for what it does not map."""
        if not job_id.strip():
            raise InvalidParameterError("job_id", MSG_REATTACH_BLANK_ID)
        if REATTACH_LOOKUP not in self.reattachment():
            reason = MSG_REATTACH_HELD if self.resumable else MSG_REATTACH_NOT_TRACKED
            raise ReattachUnsupportedError(self.name, job_id, reason)
        self.validate(request)

    def _reattached(self, request: Any, job_id: str) -> Any:
        """Where the run ``job_id`` names stands, once the checks pass; the run is adopted only once it is found."""
        self._check_reattach(request, job_id)
        progress = self.poll(request, job_id)
        self._adopt(request, job_id)
        return progress

    async def _areattached(self, request: Any, job_id: str) -> Any:
        """Async counterpart of :meth:`_reattached`."""
        self._check_reattach(request, job_id)
        progress = await self.apoll(request, job_id)
        self._adopt(request, job_id)
        return progress


class _ResearchReattach(_Reattachable):
    def reattach(self, request: ResearchRequest, job_id: str) -> ResearchJob:
        """The run ``job_id`` names, started earlier on this backend's account, as a job: asked where it is, never
        started again. ``request`` is the one the run was started with, which reading its answer may need.

        Raises:
            InvalidParameterError: before any request, if ``job_id`` is blank.
            ReattachUnsupportedError: before any request, if this backend cannot look a run up by id.
        """
        from web_router.providers.base import ResearchJob  # base imports this module

        return ResearchJob(cast("ResearchProvider", self), request, self._reattached(request, job_id))

    async def areattach(self, request: ResearchRequest, job_id: str) -> ResearchJob:
        """Async counterpart of :meth:`reattach`."""
        from web_router.providers.base import ResearchJob

        return ResearchJob(cast("ResearchProvider", self), request, await self._areattached(request, job_id))


class _BrowseReattach(_Reattachable):
    def reattach(self, request: BrowseRequest, job_id: str) -> BrowseJob:
        """The task ``job_id`` names, as :meth:`_ResearchReattach.reattach` does for a research run."""
        from web_router.providers.base import BrowseJob

        return BrowseJob(cast("BrowseProvider", self), request, self._reattached(request, job_id))

    async def areattach(self, request: BrowseRequest, job_id: str) -> BrowseJob:
        """Async counterpart of :meth:`reattach`."""
        from web_router.providers.base import BrowseJob

        return BrowseJob(cast("BrowseProvider", self), request, await self._areattached(request, job_id))
