"""A tool call's result, as the model reads it: an output's content blocks, or a failure's message."""

from __future__ import annotations

import base64
import json
import logging
import re
import traceback

from mcp_types import CallToolResult, ContentBlock, ImageContent, TextContent

from web_router._environment import reads_environment
from web_router.constants import MCP_MIME_PNG
from web_router.constants_mcp import MCP_PROVIDER_CONFIG_ASIDE, MCP_PROVIDER_CONFIG_CLAUSE
from web_router.constants_mcp_context import MCP_LOG_TOOL_RAISED, MCP_MSG_ERROR_FACTS
from web_router.constants_mcp_instructions import (
    MCP_CALLER_ADVICE,
    MCP_CALLER_ASIDE,
    MCP_MSG_KEY_HINT_CALLER,
    MCP_UNTRUSTED_MARK,
)
from web_router.exceptions import DeadlineExceededError, ProviderError, WebRouterError
from web_router.mcp.key_text import key_hint
from web_router.mcp.masking import mask_configured, mask_configured_text, render_masked
from web_router.mcp.shaping import ToolOutput, redact, redaction_note, render
from web_router.types_errors import is_retryable

_LOG = logging.getLogger(__name__)


def output_result(output: ToolOutput) -> CallToolResult:
    """A tool's output as content blocks, every configured credential masked."""
    page = None if output.text is None else mask_configured(output.text)
    return tool_result(render_masked(output.payload), page, output.png)


def tool_result(text: str, page: str | None, png: bytes | None) -> CallToolResult:
    """A served call's result: its text, the page it showed and its screenshot, each as a content block.

    The structured result is the same object as the first text block: what the model read.
    """
    text = _encodable(text)
    content: list[ContentBlock] = [TextContent(text=text)]
    if page is not None:
        content.append(TextContent(text=_encodable(page)))
    if png is not None:
        content.append(ImageContent(data=base64.b64encode(png).decode("ascii"), mime_type=MCP_MIME_PNG))
    return CallToolResult(content=content, structured_content=json.loads(text))


def _encodable(text: str) -> str:
    """``text`` with ``?`` for half a character: a page's script can leave one, and it has no UTF-8 form to send."""
    return text.encode("utf-8", "replace").decode()


def failure_result(exc: Exception, text: str | None = None) -> CallToolResult:
    """A failed call as the tool error the model reads; a bug is logged too, with its stack but not its raw text.

    ``text``, when given, is read in place of ``exc``'s own message: what a policy hook left of it.

    ``WebRouterError`` and ``ValueError`` are the library's failures and bad arguments. Anything else is a bug,
    so the operator gets its traceback, frames only: the exception's own text can quote a key, so it is masked.
    """
    text = error_text(exc) if text is None else _cleaned(text)
    if not isinstance(exc, WebRouterError | ValueError):
        frames = "".join(traceback.format_tb(exc.__traceback__))
        _LOG.error(MCP_LOG_TOOL_RAISED, type(exc).__name__, text, frames)
    if isinstance(exc, ProviderError | DeadlineExceededError):
        text = f"{render(MCP_UNTRUSTED_MARK)}\n{text}"
    return CallToolResult(content=[TextContent(text=text)], is_error=True)


def error_text(exc: Exception) -> str:
    """``exc``'s message, rewritten for MCP and redacted.

    Every tool's error is redacted, here rather than in each handler, so no
    failure path can miss it: a browse backend's own error can quote the
    session URL, and a vendor's HTTP error body rides on any method's message.
    Every configured credential's value is masked too, wherever it sits, so
    a backend that echoes a key in plain text does not hand it on.
    An ordinary message passes through untouched. A backend's failure ends in
    its ``kind`` and ``retryable``, which the text alone would leave a model to guess.
    """
    return _cleaned(_for_mcp(str(exc)) if reads_environment() else _for_caller(exc)) + _facts(exc)


def _cleaned(message: str) -> str:
    """``message`` redacted, then every configured credential masked in it."""
    text, count = redact(message)
    # Masked after redaction: a short key masked first could break a URL the redactor must still recognise.
    return mask_configured_text(str(text)) + redaction_note(count)


def _facts(exc: Exception) -> str:
    """`` (kind=..., retryable=...)`` for an error that has a kind, else nothing."""
    kind = getattr(exc, "kind", None)
    if not isinstance(kind, str):
        return ""
    retryable = getattr(exc, "retryable", None)
    retryable = is_retryable(kind) if not isinstance(retryable, bool) else retryable
    return MCP_MSG_ERROR_FACTS.format(kind=kind, retryable=str(retryable).lower())


def _for_caller(exc: Exception) -> str:
    """``exc``'s message for a caller whose router reads no environment: the library's advice to set a variable or
    pass ``provider_config`` goes, and the caller hint is said once. A backend's own text is left whole; in a
    chain's failure, only the members the library raised are rewritten."""
    if not isinstance(exc, ProviderError | DeadlineExceededError):
        text, advised = _without_advice(str(exc))
        return text + MCP_MSG_KEY_HINT_CALLER if advised else text
    text, advised, after = str(exc), False, 0
    for name, member in (getattr(exc, "failures", None) or getattr(exc, "tried_errors", {})).items():
        rewritten, cut = str(member), False
        if isinstance(member, Exception) and not isinstance(member, ProviderError | DeadlineExceededError):
            rewritten, cut = _without_advice(rewritten)
        text, after = _in_entry(text, after, name, str(member), rewritten)
        advised = advised or cut
    return text + MCP_MSG_KEY_HINT_CALLER if advised else text


def _in_entry(text: str, after: int, name: str, old: str, new: str) -> tuple[str, int]:
    """``text`` with ``name``'s own entry, the first one listed from ``after`` on, changed from ``old`` to ``new``,
    and where that entry ends. Entries are listed in order, so the same words quoted in an earlier backend's error
    are never taken for it."""
    for entry in (f"{name}: {{}}", f"{name!r}: {{!r}}"):
        start = text.find(entry.format(old), after)
        if start >= 0:
            end = start + len(entry.format(old))
            return text[:start] + entry.format(new) + text[end:], start + len(entry.format(new))
    return text, after


def _without_advice(message: str) -> tuple[str, bool]:
    """A library message without its advice to set a variable or pass ``provider_config``, and whether it had any."""
    message, asides = re.subn(MCP_CALLER_ASIDE, "", message)
    message, count = re.subn(MCP_CALLER_ADVICE, ".", message)
    return message, bool(asides or count)


def _for_mcp(message: str) -> str:
    """A library message as an MCP user can act on it: ``provider_config`` is code, so the ``.env`` route instead.

    An aside beside a setting that is not a key just goes: ``load_env`` would not set it.
    """
    message = re.sub(MCP_PROVIDER_CONFIG_ASIDE, "", message)
    rewritten, count = re.subn(MCP_PROVIDER_CONFIG_CLAUSE, "", message)
    return rewritten + key_hint() if count else message
