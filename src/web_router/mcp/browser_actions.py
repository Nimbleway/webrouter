"""The ``browser_*`` tools that act on an open session, apart from who opened it and who holds it.

Each needs only a session table, a way to keep what ``fetch_raw`` returns, and a reader of the tool's arguments, so a
server other than :class:`~web_router.mcp.tools.WebRouterTools` can offer the same tools over its own sessions.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from web_router.constants import (
    MCP_ARG_MAX_CHARS,
    MCP_ARG_REF,
    MCP_ARG_SELECTOR,
    MCP_ARG_SESSION_ID,
    MCP_BROWSER_ACTION_TIMEOUT_LIMIT,
    MCP_BROWSER_END_CLOSED,
    MCP_BROWSER_REF_PATTERN,
    MCP_BROWSER_SNAPSHOT_MAX_CHARS,
    MCP_BROWSER_SNAPSHOT_MAX_CHARS_LIMIT,
    MCP_MSG_BROWSER_ALREADY_ENDED,
    MCP_MSG_BROWSER_BAD_REF,
    MCP_MSG_BROWSER_EMPTY_SELECTOR,
    MCP_MSG_BROWSER_ONE_TARGET,
    MCP_MSG_SNAPSHOT_TRUNCATED,
    MCP_TOOL_BROWSER_CLICK,
    MCP_TOOL_BROWSER_CLOSE,
    MCP_TOOL_BROWSER_GOTO,
    MCP_TOOL_BROWSER_PRESS,
    MCP_TOOL_BROWSER_READ,
    MCP_TOOL_BROWSER_SCREENSHOT,
    MCP_TOOL_BROWSER_SNAPSHOT,
    MCP_TOOL_BROWSER_TYPE,
    MCP_TOOL_EXTRACT,
)
from web_router.mcp.browser_open import lower, noted
from web_router.mcp.browsers import BrowserSessions
from web_router.mcp.handles import Record
from web_router.mcp.shaping import ToolOutput, redaction_note, result_budget, shape_extract
from web_router.types import ExtractResponse
from web_router.types_page import PageState

_REF = re.compile(MCP_BROWSER_REF_PATTERN)


def check_target(tool: str, ref: Any, selector: Any) -> None:
    """Raise ``ValueError`` unless exactly one of ``ref`` / ``selector`` is given, and it is well formed.

    Checked here rather than left to the handle so a model's malformed ref is
    named as one, rather than surfacing as a stale element it never had.
    """
    given = [name for name, value in (("ref", ref), ("selector", selector)) if value is not None]
    if len(given) != 1:
        raise ValueError(MCP_MSG_BROWSER_ONE_TARGET.format(tool=tool, given=" and ".join(given) or "neither"))
    if ref is not None and not (isinstance(ref, str) and _REF.fullmatch(ref)):
        raise ValueError(MCP_MSG_BROWSER_BAD_REF.format(ref=ref))
    if selector is not None and not (isinstance(selector, str) and selector.strip()):
        raise ValueError(MCP_MSG_BROWSER_EMPTY_SELECTOR)


class BrowserActions:
    """The actions on the sessions in one table: navigate, look, act, read, and close."""

    def __init__(
        self,
        browsers: BrowserSessions,
        keep: Callable[..., Record],
        arguments: Callable[[str, Mapping[str, Any]], dict[str, Any]],
    ) -> None:
        """
        Args:
            browsers: The sessions the actions run on.
            keep: Stores the whole page ``browser_read`` read, scrubbed: given the tool's name and ``raw=``, it returns
                the record ``fetch_raw`` finds it under.
            arguments: Checks one tool's arguments and returns those that were set, given the tool's name.
        """
        self._browsers = browsers
        self._keep = keep
        self._arguments = arguments

    def handlers(self) -> dict[str, Callable[[Mapping[str, Any]], Awaitable[dict[str, Any] | ToolOutput]]]:
        """Each action's handler, by tool name."""
        return {
            MCP_TOOL_BROWSER_GOTO: self._goto,
            MCP_TOOL_BROWSER_SNAPSHOT: self._snapshot,
            MCP_TOOL_BROWSER_CLICK: self._click,
            MCP_TOOL_BROWSER_TYPE: self._type,
            MCP_TOOL_BROWSER_PRESS: self._press,
            MCP_TOOL_BROWSER_SCREENSHOT: self._screenshot,
            MCP_TOOL_BROWSER_READ: self._read,
            MCP_TOOL_BROWSER_CLOSE: self._close,
        }

    async def _goto(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        session_id, kwargs, lowered = self._session_kwargs(MCP_TOOL_BROWSER_GOTO, arguments)
        self._browsers.check_url(session_id, MCP_TOOL_BROWSER_GOTO, str(kwargs["url"]))
        state = await self._browsers.run(session_id, MCP_TOOL_BROWSER_GOTO, lambda handle: handle.goto(**kwargs))
        return self._page_state(session_id, state, lowered)

    async def _snapshot(self, arguments: Mapping[str, Any]) -> ToolOutput:
        session_id, kwargs, lowered = self._session_kwargs(MCP_TOOL_BROWSER_SNAPSHOT, arguments)
        kwargs.setdefault(MCP_ARG_MAX_CHARS, MCP_BROWSER_SNAPSHOT_MAX_CHARS)
        lower(kwargs, MCP_ARG_MAX_CHARS, MCP_BROWSER_SNAPSHOT_MAX_CHARS_LIMIT, lowered)
        snapshot = await self._browsers.run(
            session_id, MCP_TOOL_BROWSER_SNAPSHOT, lambda handle: handle.snapshot(**kwargs)
        )
        tree, tree_count = self._browsers.scrub(snapshot.tree)
        payload: dict[str, Any] = {
            MCP_ARG_SESSION_ID: session_id,
            "url": snapshot.url,
            "title": snapshot.title,
            "truncated": snapshot.truncated,
        }
        if snapshot.truncated:
            payload["note"] = MCP_MSG_SNAPSHOT_TRUNCATED.format(max_chars=kwargs[MCP_ARG_MAX_CHARS])
        return ToolOutput(payload=self._scrubbed(payload, tree_count, lowered), text=tree)

    async def _click(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        session_id, kwargs, lowered = self._session_kwargs(MCP_TOOL_BROWSER_CLICK, arguments)
        check_target(MCP_TOOL_BROWSER_CLICK, kwargs.get(MCP_ARG_REF), kwargs.get(MCP_ARG_SELECTOR))
        state = await self._browsers.run(session_id, MCP_TOOL_BROWSER_CLICK, lambda handle: handle.click(**kwargs))
        return self._page_state(session_id, state, lowered)

    async def _type(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        session_id, kwargs, lowered = self._session_kwargs(MCP_TOOL_BROWSER_TYPE, arguments)
        check_target(MCP_TOOL_BROWSER_TYPE, kwargs.get(MCP_ARG_REF), kwargs.get(MCP_ARG_SELECTOR))
        text = kwargs.pop("text")
        state = await self._browsers.run(session_id, MCP_TOOL_BROWSER_TYPE, lambda handle: handle.type(text, **kwargs))
        return self._page_state(session_id, state, lowered)

    async def _press(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        session_id, kwargs, lowered = self._session_kwargs(MCP_TOOL_BROWSER_PRESS, arguments)
        state = await self._browsers.run(session_id, MCP_TOOL_BROWSER_PRESS, lambda handle: handle.press(**kwargs))
        return self._page_state(session_id, state, lowered)

    async def _screenshot(self, arguments: Mapping[str, Any]) -> ToolOutput:
        session_id, kwargs, lowered = self._session_kwargs(MCP_TOOL_BROWSER_SCREENSHOT, arguments)
        shot = await self._browsers.run(
            session_id, MCP_TOOL_BROWSER_SCREENSHOT, lambda handle: handle.screenshot(**kwargs)
        )
        payload = {MCP_ARG_SESSION_ID: session_id, "url": shot.url, "width": shot.width, "height": shot.height}
        return ToolOutput(payload=self._scrubbed(payload, lowered=lowered), png=shot.png)

    async def _read(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        session_id, kwargs, lowered = self._session_kwargs(MCP_TOOL_BROWSER_READ, arguments)
        document = await self._browsers.run(session_id, MCP_TOOL_BROWSER_READ, lambda handle: handle.read(**kwargs))
        # Scrubbed before it is stored, so `fetch_raw` on this handle can only hand back what is safe.
        raw, count = self._browsers.scrub(document.model_dump(mode="json"))
        response = ExtractResponse(
            provider=self._browsers.provider_of(session_id), documents=[type(document).model_validate(raw)], raw=[raw]
        )
        record = self._keep(MCP_TOOL_BROWSER_READ, raw=raw)
        shaped = shape_extract(response, record.handle, budget=result_budget(MCP_TOOL_EXTRACT))
        return {MCP_ARG_SESSION_ID: session_id, **self._scrubbed(shaped, count, lowered)}

    async def _close(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        session_id = str(self._arguments(MCP_TOOL_BROWSER_CLOSE, arguments)[MCP_ARG_SESSION_ID])
        ended = await self._browsers.close(session_id, MCP_BROWSER_END_CLOSED)
        payload: dict[str, Any] = {MCP_ARG_SESSION_ID: session_id, "state": "released"}
        if ended is not None:
            payload["note"] = MCP_MSG_BROWSER_ALREADY_ENDED.format(reason=ended)
        return payload

    def _session_kwargs(self, tool: str, arguments: Mapping[str, Any]) -> tuple[str, dict[str, Any], list[str]]:
        """The session id, the action's keyword arguments, and a note for each one lowered to its limit."""
        kwargs = self._arguments(tool, arguments)
        lowered: list[str] = []
        # An action holds its session's lock, and a held session is never reaped.
        lower(kwargs, "timeout", MCP_BROWSER_ACTION_TIMEOUT_LIMIT, lowered)
        return str(kwargs.pop(MCP_ARG_SESSION_ID)), kwargs, lowered

    def _page_state(self, session_id: str, state: PageState, lowered: list[str]) -> dict[str, Any]:
        return self._scrubbed({MCP_ARG_SESSION_ID: session_id, **state.model_dump()}, lowered=lowered)

    def _scrubbed(self, payload: dict[str, Any], already: int = 0, lowered: list[str] | None = None) -> dict[str, Any]:
        """``payload`` with every session value redacted, and a note saying how many were and what was lowered.

        The server's own ``session_id`` is left out of the scrub: it is the
        handle the model needs for its next call, and the redactor would take
        it for a backend's session id by its name.
        """
        own = {name: value for name, value in payload.items() if name == MCP_ARG_SESSION_ID}
        scrubbed, count = self._browsers.scrub({name: value for name, value in payload.items() if name not in own})
        cleaned = {**own, **scrubbed}
        note = noted(redaction_note(count + already).strip(), lowered or [])
        if note:
            cleaned["note"] = f"{cleaned['note']} {note}" if cleaned.get("note") else note
        return dict(cleaned)
