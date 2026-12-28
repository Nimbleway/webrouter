"""Shaping the vendor tools' results: a list of vendors or endpoints, one endpoint, one vendor's answer.

A vendor's answer is its own JSON, in its own shape, so there are no rows to
drop or fields to shorten the way a search result has: what does not fit is
cut as text, and the whole of it stays behind the handle for ``fetch_raw``.
Credentials never appear here -- the router adds them to the request and
masks them out of errors -- and the answer goes through the same redaction
as every other tool's, for the tokens a vendor might echo back.

One thing is taken out of it: an image a vendor puts inside the JSON as a
``data:image/...`` string. A model cannot see one written out as text, and a
few of them fill the budget the rest of the answer needs. A short label
stands in its place, and the image stays behind the handle.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from web_router.constants_mcp_instructions import MCP_UNTRUSTED_MARK
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT_BINARY, MCP_MSG_RAW_HINT_DATA_API
from web_router.constants_vendors_mcp import (
    MCP_INLINE_IMAGE_PATTERN,
    MCP_MSG_INLINE_IMAGE,
    MCP_MSG_INLINE_IMAGES,
    MCP_MSG_VENDOR_BINARY,
    MCP_MSG_VENDOR_TRUNCATED,
)
from web_router.mcp.shaping import redact, redaction_note, render, truncate
from web_router.vendors.credentials import CredentialSource, missing_credentials
from web_router.vendors.masking import map_strings
from web_router.vendors.schema import Vendor, VendorEndpoint
from web_router.vendors.types import VendorResponse, VendorSummary

_INLINE_IMAGE = re.compile(MCP_INLINE_IMAGE_PATTERN, re.IGNORECASE)


def _fit_rows(payload: dict[str, Any], key: str, budget: int, *, shed: tuple[str, ...], hint: str) -> dict[str, Any]:
    """Make a listing fit: drop the ``shed`` fields from every row first, then rows from the end, saying so."""
    if len(render(payload)) <= budget:
        return payload
    for row in payload[key]:
        for name in shed:
            row.pop(name, None)
    total = len(payload[key])
    left_out = f"{', '.join(shed)} left out" if shed else ""

    def note() -> str:
        shown = len(payload[key])
        parts = [part for part in (left_out, f"{total - shown} of {total} rows" if shown < total else "") if part]
        return f"Shortened to fit: {' and '.join(parts)}. {hint}"

    payload["note"] = note()
    while payload[key] and len(render(payload)) > budget:
        payload[key].pop()
        payload["note"] = note()
    return payload


def shape_vendor_list(rows: list[VendorSummary], *, budget: int) -> dict[str, Any]:
    """Every vendor in a line each: what it holds, whether it is usable here, and what to set when not.

    The catalog runs past a hundred vendors, so a listing that does not fit
    loses its summaries first and then its last rows, with a note saying how
    to narrow it.
    """
    payload = {
        "vendor_count": len(rows),
        "vendors": [
            {
                "vendor": row.vendor,
                "name": row.name,
                "category": row.category,
                "summary": row.summary,
                "endpoints": row.endpoint_count,
                "configured": row.configured,
                **({"set_to_enable": row.missing} if row.missing else {}),
            }
            for row in rows
        ],
    }
    hint = "Pass category, configured, or a query to narrow it."
    return _fit_rows(payload, "vendors", budget, shed=("summary",), hint=hint)


def shape_endpoint_list(
    endpoints: list[VendorEndpoint], vendors: Mapping[str, Vendor], credentials: CredentialSource, *, budget: int
) -> dict[str, Any]:
    """Matching endpoints, best first: the id to call, what it does, and whether it is usable here.

    ``vendors`` holds each endpoint's vendor, by slug.
    """
    missing: dict[tuple[str, tuple[str, ...] | None], list[str]] = {}
    rows = []
    for endpoint in endpoints:
        vendor = vendors[endpoint.vendor]
        key = (vendor.vendor, tuple(endpoint.credentials) if endpoint.credentials is not None else None)
        if key not in missing:
            missing[key] = missing_credentials(vendor, credentials, endpoint)
        row: dict[str, Any] = {
            "endpoint": endpoint.id,
            "name": endpoint.name,
            "kind": endpoint.kind,
            "vendor": vendor.name,
            "configured": not missing[key],
        }
        if missing[key]:
            row["set_to_enable"] = missing[key]
        rows.append(row)
    payload = {"endpoint_count": len(rows), "endpoints": rows}
    hint = "Pass a narrower query, a vendor, or a smaller limit."
    return _fit_rows(payload, "endpoints", budget, shed=(), hint=hint)


def shape_endpoint(
    endpoint: VendorEndpoint, vendor: Vendor, credentials: CredentialSource, *, budget: int
) -> dict[str, Any]:
    """One endpoint in full, with the vendor-wide notes and what its credentials are called.

    The inputs and notes are never cut: a model that calls with half the
    inputs described gets a refusal for the other half. A recorded answer is
    dropped whole when it does not fit, since half of one misleads.
    """
    params = {
        name: {
            key: value
            for key, value in {
                "in": spec.location,
                "type": spec.type,
                "required": spec.required or None,
                "description": spec.description or None,
                "enum": spec.enum,
                "example": spec.example,
            }.items()
            if value is not None
        }
        for name, spec in endpoint.params.items()
    }
    payload: dict[str, Any] = {
        "endpoint": endpoint.id,
        "name": endpoint.name,
        "summary": endpoint.summary,
        "kind": endpoint.kind,
        "method": endpoint.method,
        "path": endpoint.path,
        "host": vendor.base_for(endpoint.host),
        "params": params,
        "notes": [*endpoint.notes, *vendor.notes],
        "docs_url": endpoint.docs_url,
        "credentials": {name: spec.env for name, spec in vendor.auth.credentials.items()},
        "settings": {
            name: {
                "env": spec.env,
                "default": spec.default,
                "description": spec.description,
                **({"choices": spec.choices} if spec.choices else {}),
            }
            for name, spec in vendor.settings.items()
        },
        "set_to_enable": missing_credentials(vendor, credentials, endpoint),
    }
    if endpoint.required_any:
        payload["required_any"] = endpoint.required_any
    if endpoint.required_one:
        payload["required_one"] = endpoint.required_one
    if endpoint.example_response is not None:
        payload["example_response"] = endpoint.example_response
        if len(render(payload)) > budget:
            payload["example_response"] = None
    return payload


def _without_inline_images(data: Any) -> tuple[Any, int]:
    """A copy of ``data`` with a label for every string that is a ``data:image/...`` URI, and how many there were."""
    count = 0

    def label(text: str) -> str:
        nonlocal count
        found = _INLINE_IMAGE.match(text)
        if found is None:
            return text
        count += 1
        return MCP_MSG_INLINE_IMAGE.format(media_type=found.group(1).lower(), size=len(text))

    return map_strings(data, label), count


def shape_vendor_response(response: VendorResponse, handle: str, *, budget: int) -> dict[str, Any]:
    """The vendor's answer less its inline images, whole when it fits, else cut as text; the handle holds it all."""
    images = 0
    if response.content is not None:
        kind = response.content_type or "an unknown type"
        raw = MCP_MSG_RAW_HINT_BINARY.format(handle=handle)
        data: Any = MCP_MSG_VENDOR_BINARY.format(size=len(response.content), content_type=kind, rest=raw)
        count = 0
    else:
        data, count = redact(response.data if response.data is not None else response.text)
        data, images = _without_inline_images(data)
    payload: dict[str, Any] = {
        **MCP_UNTRUSTED_MARK,
        "vendor": response.vendor,
        "endpoint": response.endpoint,
        "status_code": response.status_code,
        "handle": handle,
        "truncated": False,
        "data": data,
    }
    rest = MCP_MSG_RAW_HINT_DATA_API.format(handle=handle)
    note = redacted = redaction_note(count).strip()
    if images:
        note = f"{redacted} {MCP_MSG_INLINE_IMAGES.format(count=images)}".strip()
        payload["note"] = note + rest
    elif note:
        payload["note"] = note
    if len(render(payload)) <= budget:
        return payload
    text = data if isinstance(data, str) else render(data)
    payload["truncated"] = True
    cut = MCP_MSG_VENDOR_TRUNCATED.format(rest=rest)
    payload["note"] = f"{note} {cut}".strip()
    # Measured on the rendered answer, note included: the cut text is escaped again when rendered, so a
    # first guess at the room can still run over. Shrink by the overrun until it fits.
    room = budget - len(render({**payload, "data": ""}))
    if images and room <= 0:
        # A very small budget: the note on the cut already names the handle that holds the images.
        payload["note"] = f"{redacted} {cut}".strip()
        room = budget - len(render({**payload, "data": ""}))
    while room > 0:
        payload["data"] = truncate(text, room)
        over = len(render(payload)) - budget
        if over <= 0:
            return payload
        room -= over
    payload["data"] = ""
    return payload
