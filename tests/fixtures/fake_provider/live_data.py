"""The fake vendor's live data provider: one source, ``books_pdp``, run and described through the vendor's ledger."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

import httpx
from tests.fixtures.fake_provider.ledger import Call

from web_router.exceptions_live_data import LiveDataJobError, LiveDataSourceNotFoundError
from web_router.providers.base import LiveDataProvider
from web_router.types import ExtractedDocument, ExtractFormat
from web_router.types_live_data import (
    LIVE_DATA_PARAMETERS,
    LiveDataRequest,
    LiveDataResponse,
    LiveDataSource,
    LiveDataSourcePage,
)

if TYPE_CHECKING:
    from tests.fixtures.fake_provider.vendor import FakeVendor

SOURCE = "books_pdp"
"""The one source every fake live data backend holds."""
BROKEN = "broken_pdp"
"""A source whose run or description fails with :data:`VENDOR_WORDS` in the error."""
MISSING = "missing_pdp"
"""A source the backend says it does not hold, before any call is made."""
GONE = "retired_pdp"
"""A source the backend answers it lacks only once its run request has reached it, as a vendor's 404 does."""
FLAWED = "flawed_pdp"
"""A source whose run answers with a failed input's row, parser notes and warnings in ``extra``, and a page with a
warning, each in :data:`VENDOR_WORDS`; every other source's page has no warnings."""
CODED = "coded_pdp"
"""A source whose run answers with a failed input's row that holds only its code, with no words of the backend."""
EMPTY = {"error": "", "_errors": None, "warnings": {}}
"""What every other source's run carries in ``extra``: the backend's words, each empty."""
PARTIAL_OFFSET = 7
"""A listing from this offset comes back with one part of the backend naming :data:`VENDOR_WORDS` as its failure."""
VENDOR_WORDS = "vendor-internal-detail-7f3a"
"""Text only a backend would write, which no answer the Gateway sends may carry."""


class FakeLiveData(LiveDataProvider):
    """Runs any source with a record echoing its inputs; listing and describing are booked as their own methods.

    A listing's subject is its ``limit:offset``, and a description's the source's name. :data:`BROKEN`,
    :data:`MISSING` and :data:`PARTIAL_OFFSET` fail on purpose.
    """

    vendor: ClassVar[FakeVendor]
    name: ClassVar[str]
    api_key: str | None
    supported_parameters = LIVE_DATA_PARAMETERS
    supported_formats: frozenset[ExtractFormat] = frozenset({"markdown"})

    def _source(self) -> LiveDataSource:
        return LiveDataSource(provider=self.name, name=SOURCE, published=True, raw={"name": SOURCE})

    def _page(self, offset: int | None) -> LiveDataSourcePage:
        failures = {"part-b": VENDOR_WORDS} if offset == PARTIAL_OFFSET else {}
        return LiveDataSourcePage(
            provider=self.name, sources=[self._source()], raw={"items": [SOURCE]}, failures=failures
        )

    def _known(self, name: str) -> None:
        if name == MISSING:
            raise LiveDataSourceNotFoundError(self.name, name, hint=VENDOR_WORDS)

    def _described(self, name: str) -> LiveDataSource:
        if name == BROKEN:
            raise LiveDataJobError(self.name, VENDOR_WORDS, job_id=VENDOR_WORDS)
        return self._source()

    def _respond(self, request: LiveDataRequest, call: Call) -> LiveDataResponse:
        if request.source == GONE:
            answer = httpx.Response(404, request=httpx.Request("POST", f"https://{self.name}.test/run"))
            raise LiveDataSourceNotFoundError(
                self.name, GONE, original=httpx.HTTPStatusError("404", request=answer.request, response=answer)
            )
        self._described(request.source)
        flawed = request.source == FLAWED
        failed = {"input": dict(request.inputs), "error": VENDOR_WORDS, "error_code": "dead_page"}
        notes = {"_errors": [VENDOR_WORDS], "_warnings": [VENDOR_WORDS]}
        extra = {"errors": [failed], "results": [notes], "warnings": [VENDOR_WORDS]} if flawed else dict(EMPTY)
        if request.source == CODED:
            extra["errors"] = [{"input": dict(request.inputs), "error_code": "dead_page"}]
        return LiveDataResponse(
            provider=self.name,
            source=request.source,
            inputs=dict(request.inputs),
            data={"title": self.name},
            request_id=call.attempt_id,
            extra=extra,
            document=ExtractedDocument(
                url="", content="", format="markdown", warnings=[VENDOR_WORDS] if flawed else []
            ),
            raw={"attempt_id": call.attempt_id, **({"rows": [failed]} if flawed else {})},
        )

    def _run(self, request: LiveDataRequest) -> LiveDataResponse:
        self._known(request.source)
        return self._respond(request, self.vendor.serve(self.name, "live_data", self.api_key, request.source))

    async def _arun(self, request: LiveDataRequest) -> LiveDataResponse:
        self._known(request.source)
        call = await self.vendor.aserve(self.name, "live_data", self.api_key, request.source)
        return self._respond(request, call)

    def _list(self, *, limit: int | None, offset: int | None) -> LiveDataSourcePage:
        self.vendor.serve(self.name, "live_data_sources", self.api_key, f"{limit}:{offset}")
        return self._page(offset)

    async def _alist(self, *, limit: int | None, offset: int | None) -> LiveDataSourcePage:
        await self.vendor.aserve(self.name, "live_data_sources", self.api_key, f"{limit}:{offset}")
        return self._page(offset)

    def _get(self, name: str) -> LiveDataSource:
        self._known(name)
        self.vendor.serve(self.name, "live_data_source", self.api_key, name)
        return self._described(name)

    async def _aget(self, name: str) -> LiveDataSource:
        self._known(name)
        await self.vendor.aserve(self.name, "live_data_source", self.api_key, name)
        return self._described(name)
