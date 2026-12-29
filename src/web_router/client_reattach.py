"""``reattach_research`` and ``reattach_browse``: pick up a run started earlier, by id, without starting it again.

A job's start is what bills. A caller that kept the job id of a ``submit_research`` or ``submit_browse`` -- a process
that restarted, a worker that took over -- builds a router with the same backend credentials and reattaches here. The
run is asked where it is, and polled, waited on or cancelled like any job; nothing is resubmitted. Where the run's id
is kept, and for how long, is the caller's: the library holds none of it.

A backend that cannot look a run up by its id raises :class:`~web_router.ReattachUnsupportedError` before any
request: see :meth:`~web_router.providers.base.JobProvider.reattachment`.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from typing_extensions import Unpack

from web_router.client_requests import JsonSchema, build_browse_request, build_research_request
from web_router.hooks_jobs import gated, reattach_call
from web_router.providers.base import BrowseJob, BrowseProvider, ResearchJob, ResearchProvider
from web_router.types import Provider, ResearchEffort
from web_router.types_vendor import VendorNames, started_on

if TYPE_CHECKING:
    from web_router.hooks import PolicyHook


class _ReattachLookup:
    """What reattaching needs from the router it is mixed into."""

    if TYPE_CHECKING:
        _hooks: tuple[PolicyHook, ...]

        def get_research_provider(self, name: str | Provider | ResearchProvider | None = None) -> ResearchProvider: ...

        def get_browse_provider(self, name: str | Provider | BrowseProvider | None = None) -> BrowseProvider: ...


class SyncReattach(_ReattachLookup):
    def reattach_research(
        self,
        job_id: str,
        query: str,
        *,
        provider: str | Provider | ResearchProvider | None = None,
        output_schema: JsonSchema | None = None,
        records: list[dict[str, Any]] | None = None,
        effort: ResearchEffort | None = None,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        provider_options: dict[str, Any] | None = None,
        **names: Unpack[VendorNames[ResearchProvider]],
    ) -> ResearchJob:
        """The research run ``job_id`` names, started earlier on ``provider``, as a job: asked where it is now.

        Pass the arguments the run was submitted with: reading its answer may need them. ``provider`` is the backend
        that accepted it (the job's ``provider``), reached with this router's credentials for it.

        Raises:
            TypeError: for no ``provider`` or ``vendor``, or both.
            ReattachUnsupportedError: before any request, if ``provider`` cannot look a run up by id.
        """
        provider, provider_options = started_on(provider, provider_options, names)
        request = build_research_request(
            query,
            output_schema=output_schema,
            records=records,
            effort=effort,
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            provider_options=provider_options,
        )
        backend = self.get_research_provider(provider)
        call = reattach_call(self._hooks, "research", backend.name, request)
        return gated(backend.reattach(request, job_id), self._hooks, call)

    def reattach_browse(
        self,
        job_id: str,
        task: str,
        *,
        provider: str | Provider | BrowseProvider | None = None,
        start_url: str | None = None,
        output_schema: JsonSchema | None = None,
        max_steps: int | None = None,
        allowed_domains: list[str] | None = None,
        provider_options: dict[str, Any] | None = None,
        **names: Unpack[VendorNames[BrowseProvider]],
    ) -> BrowseJob:
        """The browse task ``job_id`` names, started earlier on ``provider``, as a job; as :meth:`reattach_research`."""
        provider, provider_options = started_on(provider, provider_options, names)
        request = build_browse_request(
            task,
            start_url=start_url,
            output_schema=output_schema,
            max_steps=max_steps,
            allowed_domains=allowed_domains,
            provider_options=provider_options,
        )
        backend = self.get_browse_provider(provider)
        call = reattach_call(self._hooks, "browse", backend.name, request)
        return gated(backend.reattach(request, job_id), self._hooks, call)


class AsyncReattach(_ReattachLookup):
    async def reattach_research(
        self,
        job_id: str,
        query: str,
        *,
        provider: str | Provider | ResearchProvider | None = None,
        output_schema: JsonSchema | None = None,
        records: list[dict[str, Any]] | None = None,
        effort: ResearchEffort | None = None,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        provider_options: dict[str, Any] | None = None,
        **names: Unpack[VendorNames[ResearchProvider]],
    ) -> ResearchJob:
        """Async counterpart of :meth:`SyncReattach.reattach_research`."""
        provider, provider_options = started_on(provider, provider_options, names)
        request = build_research_request(
            query,
            output_schema=output_schema,
            records=records,
            effort=effort,
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            provider_options=provider_options,
        )
        backend = self.get_research_provider(provider)
        call = await asyncio.to_thread(reattach_call, self._hooks, "research", backend.name, request)
        return gated(await backend.areattach(request, job_id), self._hooks, call)

    async def reattach_browse(
        self,
        job_id: str,
        task: str,
        *,
        provider: str | Provider | BrowseProvider | None = None,
        start_url: str | None = None,
        output_schema: JsonSchema | None = None,
        max_steps: int | None = None,
        allowed_domains: list[str] | None = None,
        provider_options: dict[str, Any] | None = None,
        **names: Unpack[VendorNames[BrowseProvider]],
    ) -> BrowseJob:
        """Async counterpart of :meth:`SyncReattach.reattach_browse`."""
        provider, provider_options = started_on(provider, provider_options, names)
        request = build_browse_request(
            task,
            start_url=start_url,
            output_schema=output_schema,
            max_steps=max_steps,
            allowed_domains=allowed_domains,
            provider_options=provider_options,
        )
        backend = self.get_browse_provider(provider)
        call = await asyncio.to_thread(reattach_call, self._hooks, "browse", backend.name, request)
        return gated(await backend.areattach(request, job_id), self._hooks, call)
