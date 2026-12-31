"""Policy hooks around a whole MCP tool call: its name and arguments before it runs, what the model reads after.

Every served tool is checked, a browser tool's page text and a tool's error text included, and a handle whose
result a hook refused or filtered is dropped, so neither ``fetch_raw`` nor a poll brings it back. Each backend
the tool would send to is checked too, under the tool call's id (:mod:`web_router.hooks_attempts`); the router
inside the server runs no hooks of its own, so a response is not checked twice.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from mcp_types import CallToolResult

from web_router.constants import MCP_ARG_HANDLE, MCP_TOOL_FETCH_RAW
from web_router.constants_fetch_raw import MCP_ARG_TEXT
from web_router.constants_mcp_context import MCP_MSG_RAW_CHECKING
from web_router.constants_policy import MSG_POLICY_PAGE_REMOVED, POLICY_PAGE_FIELD, POLICY_PART_REMOVED
from web_router.exceptions_policy import PolicyError
from web_router.hooks import PolicyCall, aafter, abefore, acheck_request, policy_call
from web_router.hooks_attempts import checking_attempts
from web_router.mcp.hooks_config import configured_hooks
from web_router.mcp.masking import mask_configured, render_masked
from web_router.mcp.messages import error_text, failure_result
from web_router.mcp.raw_tool import fetch_raw_tool

if TYPE_CHECKING:
    from web_router.mcp.handles import Record
    from web_router.mcp.tools import WebRouterTools


_PLANNED: ContextVar[PolicyCall | None] = ContextVar("web_router_planned_call", default=None)
"""The call a ``web_run`` plan ran, whose response the tool's result is checked as."""
_TOOL_CALL: ContextVar[PolicyCall | None] = ContextVar("web_router_tool_call", default=None)
"""The tool call being served, once checked."""


async def check_plan(tool: str, params: Mapping[str, Any]) -> None:
    """The hooks' check of the call a ``web_run`` plan will run, as a call of its own method.

    Raises:
        PolicyError: when a hook refuses it.
    """
    owner = _TOOL_CALL.get()  # the web_run call it is part of: one id for all of its checks
    call_id = None if owner is None else owner.id
    _PLANNED.set(await acheck_request(configured_hooks(), tool, {"tool": tool, "arguments": dict(params)}, call_id))


class ToolChecks:
    """One tool call's hooks: none for a tool the server does not serve, which never runs."""

    def __init__(self, tools: WebRouterTools, name: str, arguments: Mapping[str, Any]) -> None:
        self._tools, self._name, self._arguments = tools, name, arguments
        self._call: PolicyCall | None = None

    async def before(self) -> None:
        """The hooks' check of the tool's name and arguments.

        Raises:
            PolicyError: when a hook refuses the call.
        """
        _PLANNED.set(None)
        _TOOL_CALL.set(None)
        if self._name in self._tools.served and (hooks := configured_hooks()):
            call = policy_call(self._name, {"tool": self._name, "arguments": dict(self._arguments)})
            await abefore(hooks, call)
            self._call = call
            _TOOL_CALL.set(call)

    def attempts(self) -> AbstractContextManager[None]:
        """Each backend the tool sends to, checked first as this call; nothing checked for a call never checked."""
        return checking_attempts(configured_hooks(), self._call)

    async def failed(self, exc: Exception) -> CallToolResult:
        """The tool error the model reads for ``exc``, once the hooks have checked its text like a result."""
        if self._call is None:
            return failure_result(exc)
        try:  # the error text can quote a backend's reply
            # a fetch's error decides nothing about the result, so it must not hold back a fetch beside it
            with nullcontext() if self._name == MCP_TOOL_FETCH_RAW else self._checking():
                checked = await aafter(configured_hooks(), _PLANNED.get() or self._call, {"error": error_text(exc)})
        except Exception as refused:  # a hook's own failure too
            handle = str(self._arguments.get("handle", ""))
            polled = self._tools.store.get(handle) if isinstance(refused, PolicyError) else None
            if polled and self._name == f"{polled.tool}_status":
                self._tools.store.drop(handle)  # a job whose poll was refused is not polled again
            return failure_result(refused)
        return failure_result(exc, None if checked is None else str(checked.get("error", "")))

    async def after(self, text: str, page: str | None, handle: str) -> tuple[str, str | None]:
        """The result ``text`` and a browser tool's ``page`` text as the hooks leave them, the page as a notice.

        Raises:
            PolicyError: when a hook refuses the result; its ``handle`` is dropped.
            PolicyUnavailableError: when a check gets no answer; its ``handle`` stays, and ``fetch_raw`` checks
                the result before it shows it.
            ValueError: when another call's check of a ``fetch_raw`` handle has not ended; the ``handle`` stays.
        """
        if self._call is None:
            return text, page
        data = json.loads(text)
        if self._name == MCP_TOOL_FETCH_RAW and "page" in data:  # a page alone could split what a hook must see whole
            data = await self._whole(data)
        sent = data if page is None else {**data, POLICY_PAGE_FIELD: [{"content": page}]}
        call = _PLANNED.get() or self._call
        record = self._tools.store.get(handle)
        running = record and self._name == f"{record.tool}_status" and record.raw is None  # a poll with no payload yet
        waiting = record.unchecked if record and self._name != MCP_TOOL_FETCH_RAW and not running else {}
        waiting[call.method, text] = call  # until the check below passes it
        checked = None
        try:
            with self._checking(handle):
                checked = await aafter(configured_hooks(), call, sent)
                if record and self._name == MCP_TOOL_FETCH_RAW:
                    await self._owed(record)  # last, so that it covers a poll that ended meanwhile
        except PolicyError:  # a check with no answer keeps the result, so the retry it asks for can find it
            self._tools.store.drop(handle)
            raise
        except BaseException:
            if checked is not None:  # a hook changed this result, whatever the waiting checks said
                self._tools.store.drop(handle)
            waiting[call.method, text] = call  # again, as an equal result that passed meanwhile took it out
            raise
        if checked is None:
            _answered(waiting, call, text)
            if self._name == MCP_TOOL_FETCH_RAW and handle in self._tools.store.checking:  # a check begun beside this
                raise ValueError(MCP_MSG_RAW_CHECKING.format(handle=handle))
            return text, page
        self._tools.store.drop(handle)  # what a hook removed must not come back through fetch_raw or a poll
        pages = checked.pop(POLICY_PAGE_FIELD, None)
        if page is not None:
            kept = pages[0].get("content") if isinstance(pages, list) and pages and isinstance(pages[0], dict) else None
            page = mask_configured(kept) if isinstance(kept, str) else MSG_POLICY_PAGE_REMOVED
        return render_masked(checked), page  # a hook's edit is masked like any result

    async def _owed(self, record: Record) -> None:
        """Check each of ``record``'s results that has no policy decision yet.

        Raises:
            PolicyError: when a hook refuses or changes that result, or ``record`` was dropped meanwhile.
            PolicyUnavailableError: when a check gets no answer again.
        """
        while record.unchecked:
            (_, text), call = next(iter(record.unchecked.items()))
            if await aafter(configured_hooks(), call, mask_configured(json.loads(text))) is not None:
                raise PolicyError(POLICY_PART_REMOVED)
            _answered(record.unchecked, call, text)
        if self._tools.store.get(record.handle) is not record:  # a poll was refused, or newer results took its place
            raise PolicyError(POLICY_PART_REMOVED)

    async def _whole(self, page: dict[str, Any]) -> dict[str, Any]:
        """What a ``fetch_raw`` page was cut from: the whole of a read page's text, or the whole payload."""
        handle = {MCP_ARG_HANDLE: self._arguments.get(MCP_ARG_HANDLE)}
        if self._arguments.get(MCP_ARG_TEXT) is True:
            return {**page, "page": self._tools.record(MCP_TOOL_FETCH_RAW, handle).text}
        return await fetch_raw_tool(self._tools, handle)

    @contextmanager
    def _checking(self, handle: str = "") -> Iterator[None]:
        """Mark the call's handles as being checked, so a ``fetch_raw`` beside it cannot read them meanwhile."""
        held = {handle, str(self._arguments.get("handle", ""))} - {""}
        self._tools.store.checking.extend(held)
        try:
            yield
        finally:
            for done in held:
                self._tools.store.checking.remove(done)


def _answered(waiting: dict[tuple[str, str], PolicyCall], call: PolicyCall, text: str) -> None:
    """Take ``call``'s check of ``text`` out of ``waiting``, and leave the one an equal result put in its place."""
    if waiting.get((call.method, text)) is call:
        del waiting[call.method, text]
