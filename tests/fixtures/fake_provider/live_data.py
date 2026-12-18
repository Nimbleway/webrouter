"""The fake vendor's live data provider: runs any source, describes one, and fails on any other name as a 404."""

from __future__ import annotations

from tests.fixtures.fake_provider.ledger import Call, Step
from tests.fixtures.fake_provider.providers import Served
from tests.fixtures.fake_provider.vendor import _failure

from web_router.providers.base import LiveDataProvider
from web_router.types import ExtractFormat
from web_router.types_live_data import (
    LIVE_DATA_PARAMETERS,
    LiveDataRequest,
    LiveDataResponse,
    LiveDataSource,
    LiveDataSourcePage,
)

SOURCE = "fake_pdp"
"""The one live data source every fake vendor holds."""


class FakeLiveData(Served, LiveDataProvider):
    """Runs any source name; its catalogue, which is free and never booked, holds :data:`SOURCE` alone.

    Describing any other name fails as a vendor's 404 would.
    """

    supported_parameters = LIVE_DATA_PARAMETERS
    supported_formats: frozenset[ExtractFormat] = frozenset({"markdown"})

    def _respond(self, request: LiveDataRequest, call: Call) -> LiveDataResponse:
        record = {"title": f"{self.name} record", "inputs": dict(request.inputs)}
        return LiveDataResponse(
            provider=self.name,
            source=request.source,
            inputs=dict(request.inputs),
            data=record,
            request_id=call.attempt_id,
            raw={"attempt_id": call.attempt_id},
        )

    def _run(self, request: LiveDataRequest) -> LiveDataResponse:
        return self._respond(request, self._serve("live_data", request.source))

    async def _arun(self, request: LiveDataRequest) -> LiveDataResponse:
        return self._respond(request, await self._aserve("live_data", request.source))

    def _source(self, name: str = SOURCE) -> LiveDataSource:
        if name != SOURCE:
            raise _failure(self.name, "live_data.describe", Step.fail(404))
        schema = {"type": "object", "required": ["url"], "properties": {"url": {"type": "string"}}}
        return LiveDataSource(provider=self.name, name=SOURCE, description="a product page", input_schema=schema)

    def _list(self, *, limit: int | None, offset: int | None) -> LiveDataSourcePage:
        sources = [self._source()][offset or 0 :][:limit]
        return LiveDataSourcePage(provider=self.name, sources=sources, total=1, offset=offset, limit=limit)

    async def _alist(self, *, limit: int | None, offset: int | None) -> LiveDataSourcePage:
        return self._list(limit=limit, offset=offset)

    def _get(self, name: str) -> LiveDataSource:
        return self._source(name)

    async def _aget(self, name: str) -> LiveDataSource:
        return self._source(name)
