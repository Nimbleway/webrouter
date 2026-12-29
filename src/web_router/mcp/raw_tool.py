"""The ``fetch_raw`` tool: a result's whole payload, by the handle the shaped result carried.

Kept out of :mod:`web_router.mcp.tools`, which is at its size limit.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from web_router.constants import MCP_ARG_MAX_CHARS, MCP_BROWSER_TOOLS, MCP_TOOL_FETCH_RAW
from web_router.constants_fetch_raw import (
    MCP_ARG_TEXT,
    MCP_MSG_NO_TEXT,
    MCP_MSG_TEXT_MOVED,
    MCP_MSG_TEXT_NEXT_PAGE,
    MCP_MSG_TEXT_NOT_BOOLEAN,
    MCP_MSG_TEXT_PAGE,
    MCP_TEXT_PAGE_MAX_CHARS,
)
from web_router.constants_mcp_browser import MCP_MSG_BROWSER_READ_CUT_RAW
from web_router.constants_mcp_context import (
    MCP_ARG_OFFSET,
    MCP_MSG_NO_RAW,
    MCP_MSG_RAW_CHECKING,
    MCP_MSG_RAW_NEXT_PAGE,
    MCP_MSG_RAW_PAGE,
)
from web_router.constants_mcp_raw import (
    MCP_MSG_RAW_HINT_BINARY,
    MCP_MSG_RAW_HINT_GAP,
    MCP_MSG_RAW_HINT_SAMPLES,
    MCP_MSG_RAW_HINT_VIEW,
    MCP_MSG_RAW_HINTS,
    MCP_MSG_RAW_NOT_SERVED,
)
from web_router.mcp.handles import Record
from web_router.mcp.masking import configured_stamp, mask_configured
from web_router.mcp.paging import MIN_PAGE_CHARS, page_argument, page_of
from web_router.mcp.paging import page_end as page_end  # re-exported: callers import it from here
from web_router.mcp.shaping import max_response_chars, redact, redaction_note
from web_router.mcp.shaping_fit import render
from web_router.providers.base import BrowseJob

if TYPE_CHECKING:
    from web_router.mcp.tools import WebRouterTools


@dataclass(frozen=True)
class _Pages:
    """A payload's masked JSON, for the raw object and the credentials it was masked with."""

    raw: Any
    secrets: int
    text: str
    note: str | None


async def fetch_raw_tool(tools: WebRouterTools, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The backend's payload with every configured credential's value masked; a browse or browser one redacted too.

    With ``offset`` or ``max_chars``, one page of the payload's JSON instead of the whole of it. With ``text``, one
    page of a read page's text instead of its payload.
    """
    record = tools.record(MCP_TOOL_FETCH_RAW, arguments)
    if record.handle in tools.store.checking:
        raise ValueError(MCP_MSG_RAW_CHECKING.format(handle=record.handle))
    as_text: object = arguments.get(MCP_ARG_TEXT)
    if as_text is not None and not isinstance(as_text, bool):
        raise ValueError(MCP_MSG_TEXT_NOT_BOOLEAN.format(name=MCP_ARG_TEXT, value=as_text))
    if as_text:
        if record.text is None:
            raise ValueError(MCP_MSG_NO_TEXT.format(handle=record.handle))
        return _text_page(record, _masked_text(record, record.text), arguments)
    if record.raw is None:
        raise ValueError(MCP_MSG_NO_RAW.format(handle=record.handle))
    offset = page_argument(arguments, MCP_ARG_OFFSET, minimum=0)
    max_chars = page_argument(arguments, MCP_ARG_MAX_CHARS, minimum=MIN_PAGE_CHARS)
    if offset is None and max_chars is None:
        # Deliberately unbounded unless a page is asked for: this tool exists to hand back exactly what
        # the shaped result could not carry.
        raw, note = _masked(record)
        return {"handle": record.handle, "tool": record.tool, "raw": raw, **({"note": note} if note else {})}
    return _page(record, offset or 0, max_chars or max_response_chars())


def _text_page(record: Record, text: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """One page of a read page's text, from ``offset``: what a cut result left out, with nothing repeated.

    Capped at :data:`MCP_TEXT_PAGE_MAX_CHARS` whatever ``max_chars`` asks, so one call cannot flood the context.

    Raises:
        ValueError: for an offset past the end, or one that masking a credential loaded since has moved.
    """
    offset = page_argument(arguments, MCP_ARG_OFFSET, minimum=0) or 0
    asked = page_argument(arguments, MCP_ARG_MAX_CHARS, minimum=MIN_PAGE_CHARS) or max_response_chars()
    if record.text_unmoved is not None and offset > record.text_unmoved and offset not in record.text_offsets:
        raise ValueError(MCP_MSG_TEXT_MOVED.format(offset=offset, handle=record.handle, restart=record.text_unmoved))
    size = min(asked, MCP_TEXT_PAGE_MAX_CHARS)
    page = page_of(record, text, offset, size, says=MCP_MSG_TEXT_PAGE, says_next=MCP_MSG_TEXT_NEXT_PAGE)
    if "next_offset" in page:
        record.text_offsets.add(page["next_offset"])
    return page


def _masked_text(record: Record, text: str) -> str:
    """``record``'s page text, masked again only when a credential was added or changed since it was.

    A mask rarely has its credential's length, so offsets given out before may point elsewhere in the new text:
    ``text_unmoved`` keeps how far they still hold. A view of a page gives several at once, so reading on from one
    says nothing of the others: past that point only the offsets given since are taken.
    """
    if record.text_stamp == (stamp := configured_stamp()):
        return text
    masked: str = mask_configured(text)
    if masked != text:
        unmoved = next((at for at, (old, new) in enumerate(zip(text, masked, strict=False)) if old != new), len(masked))
        record.text_unmoved = unmoved if record.text_unmoved is None else min(unmoved, record.text_unmoved)
        record.text_offsets.clear()
    record.text, record.text_stamp = masked, stamp
    return masked


def _masked(record: Record) -> tuple[Any, str | None]:
    """``record``'s payload as ``fetch_raw`` may show it, and the redaction note if anything was redacted."""
    if not isinstance(record.job, BrowseJob) and record.tool not in MCP_BROWSER_TOOLS:
        return mask_configured(record.raw), None
    # A browse payload is the one that is not handed back verbatim: it can
    # carry the session the agent ran in, and a live view or a key-bearing
    # CDP URL is control of a billed browser, not data about the task.
    raw, count = redact(record.raw)
    raw = mask_configured(raw)  # after redaction, so a masked short key cannot hide a URL from it
    return raw, redaction_note(count).strip() if count else None


def _pages(record: Record) -> _Pages:
    """``record``'s masked JSON, built once for all its pages.

    Built again only when the payload is a new object (a research run that finished since) or a credential was
    added or changed (``load_env``), so the mask it carries is always the current one.
    """
    secrets = configured_stamp()
    cached = record.pages
    if isinstance(cached, _Pages) and cached.raw is record.raw and cached.secrets == secrets:
        return cached
    raw, note = _masked(record)
    pages = _Pages(raw=record.raw, secrets=secrets, text=render(raw), note=note)
    record.pages = pages
    return pages


def _page(record: Record, offset: int, max_chars: int) -> dict[str, Any]:
    """One page of the payload's JSON, from ``offset``, and where the next one starts.

    A client that shortens a long tool result keeps its start and end and drops the middle: Codex CLI 0.167 keeps
    about 10 KiB, while a finished research run's payload is two to three times its report, 40,000 characters and
    more. The whole payload in one result reached such a model with its middle gone; pages of it reach it whole, a
    page per call, and a model stops once it has what it needs. Masking and redaction ran on the whole payload
    first, so a page boundary cannot split a credential or a session URL out of their reach.
    """
    pages = _pages(record)
    page = page_of(record, pages.text, offset, max_chars, says=MCP_MSG_RAW_PAGE, says_next=MCP_MSG_RAW_NEXT_PAGE)
    if pages.note:
        page["note"] = f"{pages.note} {page['note']}"
    return page


def without_raw_hints(payload: dict[str, Any]) -> None:
    """Take every pointer to ``fetch_raw`` out of a shaped result, for a caller who cannot call it.

    A result can carry several, so what it says instead is said once. ``data`` is read only for the pointer that
    describes a data API's binary answer there: anything else in it is the vendor's own text, left as it came.
    """
    handle = payload.get("handle")
    if MCP_MSG_RAW_HINT_VIEW in str(payload.get("note")):  # only this read has pointers of ours in its page text
        for document in payload["documents"]:
            document["content"] = _without(document["content"], MCP_MSG_RAW_HINT_GAP, handle)
    for key, hints in (("note", MCP_MSG_RAW_HINTS), ("data", (MCP_MSG_RAW_HINT_BINARY,))):
        if not isinstance(text := payload.get(key), str):
            continue
        kept = text.replace(MCP_MSG_RAW_HINT_SAMPLES.format(handle=handle), "")
        kept = kept.replace(MCP_MSG_BROWSER_READ_CUT_RAW, "") if key == "note" else kept
        rest = kept
        for hint in hints:
            rest = _without(rest, hint, handle)
        payload[key] = kept if rest == kept else rest + MCP_MSG_RAW_NOT_SERVED


def _without(text: str, hint: str, handle: object) -> str:
    """``text`` without ``hint``, whatever offset it gives: the one part that differs from note to note."""
    said = r"\d+".join(re.escape(part.format(handle=handle)) for part in hint.split("{offset}"))
    return re.sub(said, "", text)
