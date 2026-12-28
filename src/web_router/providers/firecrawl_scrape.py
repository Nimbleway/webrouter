"""Normalize an accepted Firecrawl scrape without losing text to optional metadata."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field, TypeAdapter, ValidationError

from web_router.constants_firecrawl import FIRECRAWL_EXTRACT_FORMATS
from web_router.types import ExtractedDocument, ExtractFormat

_MAPPED_METADATA_FIELDS = frozenset({"title", "statusCode", "sourceURL"})
# HTTP statuses start at 100, which also refuses a boolean: pydantic reads one as 1 or 0.
_STATUS_CODE: TypeAdapter[int | None] = TypeAdapter(Annotated[int, Field(ge=100)] | None)


def scrape_document(
    url: str, body_format: ExtractFormat, data: dict[str, Any], metadata: dict[str, Any]
) -> ExtractedDocument:
    """Map Firecrawl's document, using defaults for unusable metadata."""
    source_url = metadata.get("sourceURL")
    title = metadata.get("title")
    extra_metadata = {key: value for key, value in metadata.items() if key not in _MAPPED_METADATA_FIELDS}
    try:
        status_code = _STATUS_CODE.validate_python(metadata.get("statusCode"))
    except ValidationError:
        status_code = None
        extra_metadata["statusCode"] = metadata["statusCode"]

    return ExtractedDocument(
        url=(source_url or url) if isinstance(source_url, str) else url,
        title=title if isinstance(title, str) else "",
        content=data.get(FIRECRAWL_EXTRACT_FORMATS[body_format]) or "",
        format=body_format,
        status_code=status_code,
        # Firecrawl repeats some keys at both levels, so keep metadata nested.
        extra={
            "metadata": extra_metadata,
            **{
                key: value
                for key, value in data.items()
                if key not in {"metadata", *FIRECRAWL_EXTRACT_FORMATS.values()}
            },
        },
    )
