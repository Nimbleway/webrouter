"""The fake vendor's live data provider: one source, ``books_pdp``, run and described through the vendor's ledger."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from tests.fixtures.fake_provider.ledger import Call

from web_router.providers.base import LiveDataProvider
from web_router.types import ExtractFormat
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


class FakeLiveData(LiveDataProvider):
    """Runs any source with a record echoing its inputs; listing and describing are booked as their own methods.

    A listing's subject is its ``limit:offset``, and a description's the source's name.
    """

    vendor: ClassVar[FakeVendor]
    name: ClassVar[str]
    api_key: str | None
    supported_parameters = LIVE_DATA_PARAMETERS
    supported_formats: frozenset[ExtractFormat] = frozenset({"markdown"})

    def _source(self) -> LiveDataSource:
        return LiveDataSource(provider=self.name, name=SOURCE, published=True, raw={"name": SOURCE})

    def _respond(self, request: LiveDataRequest, call: Call) -> LiveDataResponse:
        return LiveDataResponse(
            provider=self.name,
            source=request.source,
            inputs=dict(request.inputs),
            data={"title": self.name},
            request_id=call.attempt_id,
            raw={"attempt_id": call.attempt_id},
        )

    def _run(self, request: LiveDataRequest) -> LiveDataResponse:
        return self._respond(request, self.vendor.serve(self.name, "live_data", self.api_key, request.source))

    async def _arun(self, request: LiveDataRequest) -> LiveDataResponse:
        call = await self.vendor.aserve(self.name, "live_data", self.api_key, request.source)
        return self._respond(request, call)

    def _list(self, *, limit: int | None, offset: int | None) -> LiveDataSourcePage:
        self.vendor.serve(self.name, "live_data_sources", self.api_key, f"{limit}:{offset}")
        return LiveDataSourcePage(provider=self.name, sources=[self._source()], raw={"items": [SOURCE]})

    async def _alist(self, *, limit: int | None, offset: int | None) -> LiveDataSourcePage:
        await self.vendor.aserve(self.name, "live_data_sources", self.api_key, f"{limit}:{offset}")
        return LiveDataSourcePage(provider=self.name, sources=[self._source()], raw={"items": [SOURCE]})

    def _get(self, name: str) -> LiveDataSource:
        self.vendor.serve(self.name, "live_data_source", self.api_key, name)
        return self._source()

    async def _aget(self, name: str) -> LiveDataSource:
        await self.vendor.aserve(self.name, "live_data_source", self.api_key, name)
        return self._source()
