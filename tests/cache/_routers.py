"""What the router cache tests share: URLs, a call on either router, and backends that read chosen URLs."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from tests.conftest import FakeExtractProvider
from web_router import ExtractedDocument, ExtractFailure, ExtractResponse

A, B, C = "https://example.com/a", "https://example.com/b", "https://example.com/c"
PDF = "https://example.com/report.pdf"
Q = "nvidia q3 earnings"
Build = Callable[..., Any]
AUTO = {"provider_config": {"auto": {"chain": ["first", "second"], "document_parser": "parser"}}}


async def of(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def reads(name: str, *only: str) -> type[FakeExtractProvider]:
    """A backend that reads the URLs in ``only``, or every URL when none is named, and reports the rest failed."""

    class Reads(FakeExtractProvider):
        batches_urls = True

        def _respond(self, request: Any, urls: list[str]) -> ExtractResponse:
            self.calls.append(list(urls))
            read = [url for url in urls if not only or url in only]
            return ExtractResponse(
                provider=name,
                documents=[ExtractedDocument(url=u, content=f"{name} read " * 9, format="markdown") for u in read],
                failures=[ExtractFailure(url=u, error="HTTP 503", status_code=503) for u in urls if u not in read],
            )

    Reads.name = name
    return Reads
