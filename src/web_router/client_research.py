"""``research()`` and ``submit_research()`` on the routers, kept apart so ``client.py`` stops growing.

:class:`~web_router.WebRouter` and :class:`~web_router.AsyncWebRouter` take these as mixins, so
``router.research`` is where it always was, as :mod:`web_router.client_answer` holds ``answer``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from typing_extensions import Unpack

from web_router.client_names import CallNames, call_names
from web_router.client_requests import JsonSchema, build_research_request
from web_router.constants import RESEARCH_TIMEOUT
from web_router.providers.base import ResearchJob, ResearchProvider
from web_router.routing import Budget
from web_router.routing.routed import AsyncRouted, SyncRouted
from web_router.routing.submitted import asubmitted, submitted
from web_router.types import Provider, ResearchEffort, ResearchResponse
from web_router.types_vendor import VendorNames, vendor_names


class _ResearchLookup:
    """The lookup the methods here call, which the routers' shared base defines."""

    if TYPE_CHECKING:

        def get_research_provider(self, name: str | Provider | ResearchProvider | None = None) -> ResearchProvider: ...


class SyncResearch(_ResearchLookup, SyncRouted):
    def research(
        self,
        query: str,
        *,
        provider: str | Provider | ResearchProvider | None = None,
        output_schema: JsonSchema | None = None,
        records: list[dict[str, Any]] | None = None,
        effort: ResearchEffort | None = None,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        timeout: float | None = RESEARCH_TIMEOUT,
        provider_options: dict[str, Any] | None = None,
        budget: Budget | None = None,
        **names: Unpack[CallNames[ResearchProvider]],
    ) -> ResearchResponse:
        """Research a question through ``provider`` (or the router's default), and wait.

        Unlike :meth:`search`, this is a job: the backend reasons over several
        turns and answers in minutes rather than milliseconds. It blocks until
        it has an answer, so do not call it on a request thread -- use
        :meth:`submit_research` there and poll the job.

        Passing ``output_schema`` asks for a structured answer instead of prose,
        as JSON Schema or as the pydantic model to take one from. Adding
        ``records`` on top of it enriches rows you already hold, one filled-in
        object per row.

        Args:
            timeout: Seconds to wait. ``None`` waits as long as the run takes.
                Running out raises :class:`~web_router.ResearchTimeoutError` and
                leaves the run going rather than cancelling it.
        """
        provider, provider_options, goal = call_names(provider, provider_options, names)
        request = build_research_request(
            query,
            output_schema=output_schema,
            records=records,
            effort=effort,
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            provider_options=provider_options,
        )
        chain = self.get_research_provider(provider)
        return self._routed(chain, request, budget, lambda r: chain.research(r, timeout=timeout), goal)

    def submit_research(
        self,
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
        """Start a research run and hand back the job, without waiting for it.

        The same call as :meth:`research` up to the point the backend accepts the run. What comes back
        polls with :meth:`~web_router.ResearchJob.status` and blocks with :meth:`~web_router.ResearchJob.result`,
        so a caller with something else to do can go and do it.
        """
        provider, provider_options = vendor_names(provider, provider_options, names)
        request = build_research_request(
            query,
            output_schema=output_schema,
            records=records,
            effort=effort,
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            provider_options=provider_options,
        )
        return submitted("research", self.get_research_provider(provider), request, self)


class AsyncResearch(_ResearchLookup, AsyncRouted):
    async def research(
        self,
        query: str,
        *,
        provider: str | Provider | ResearchProvider | None = None,
        output_schema: JsonSchema | None = None,
        records: list[dict[str, Any]] | None = None,
        effort: ResearchEffort | None = None,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        timeout: float | None = RESEARCH_TIMEOUT,
        provider_options: dict[str, Any] | None = None,
        budget: Budget | None = None,
        **names: Unpack[CallNames[ResearchProvider]],
    ) -> ResearchResponse:
        """Research a question through ``provider`` (or the router's default), and await it.

        As on the sync router, except that waiting gives the event loop back
        rather than holding a thread -- which is what makes running several
        research questions at once reasonable here and not there.
        """
        provider, provider_options, goal = call_names(provider, provider_options, names)
        request = build_research_request(
            query,
            output_schema=output_schema,
            records=records,
            effort=effort,
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            provider_options=provider_options,
        )
        chain = self.get_research_provider(provider)
        return await self._arouted(chain, request, budget, lambda r: chain.aresearch(r, timeout=timeout), goal)

    async def submit_research(
        self,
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
        """Start a research run and hand back the job, without awaiting it.

        Await :meth:`~web_router.ResearchJob.aresult` when you want the answer.
        """
        provider, provider_options = vendor_names(provider, provider_options, names)
        request = build_research_request(
            query,
            output_schema=output_schema,
            records=records,
            effort=effort,
            include_domains=include_domains,
            exclude_domains=exclude_domains,
            provider_options=provider_options,
        )
        return await asubmitted("research", self.get_research_provider(provider), request, self)
